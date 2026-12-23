"""Puts a new build of a game into the one that is running, without stopping it.

relink.py works out what goes where; this carries it to the console and remembers what
earlier reloads of the same run left there.
"""

from __future__ import annotations

import asyncio
import json
import struct
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from dataclasses import astuple, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

from rc3ds import arm, ownership
from rc3ds.arena import Arena, Staged, stage_patch, stage_start
from rc3ds.builds import Builds
from rc3ds.connection import Connection
from rc3ds.dwarf import Dwarf
from rc3ds.image import Image, ImageError, Item, Key, Kind
from rc3ds.leftovers import Leftovers
from rc3ds.probe import Probe
from rc3ds.protocol.messages import (
    CrashReportResponse,
    GameRestartRequest,
    LiveInfoResponse,
    MemoryCopy,
)
from rc3ds.relink import NewValue, Placed, Plan, Relink, Running
from rc3ds.turns import in_turn

AnswerT = TypeVar("AnswerT")
DoneT = TypeVar("DoneT")

RELOADABLE = "__rc3ds_reload__"
"""What probe.mk defines in a game compiled so that its functions can be replaced."""
ARENA_SIZE = 64 * 1024
"""How much memory a reload takes at least, so that the next ones need take none."""
_MOST_RUNS = 16
_LEFT = ".left"
_MOST_NAMES = 5
_WATCH_SECONDS = 0.05
_MOST_SECONDS_TO_END = 10.0
_START_POLL = 0.005


class ReloadError(Exception):
    """The running game stays as it was."""


@dataclass(frozen=True, slots=True)
class Function:
    """A function that a reload put in the arena, and where its build's ELF has it."""

    address: int
    size: int
    build: int
    elf_address: int


@dataclass(frozen=True, slots=True)
class Run:
    """One run of a game, from its start to its end, as reloads have left it."""

    run: int
    started: int
    """The digest of the build it started from."""
    loaded: int
    """The digest of the build loaded last."""
    running: Running = field(default_factory=Running)
    arena: Arena = field(default_factory=Arena)
    functions: tuple[Function, ...] = ()
    hooks: Arena = field(default_factory=Arena)
    """Memory that the profiler puts its hooks in, each time over the last ones."""

    def moved(self) -> dict[int, int]:
        """Where the functions are that a reload put in the arena for the build loaded last,
        by where its ELF has them."""
        return {
            function.elf_address: function.address
            for function in self.functions
            if function.build == self.loaded
        }

    def locate(self, address: int) -> tuple[int, int]:
        """The build that holds the code at address, and where its ELF has it."""
        for function in reversed(self.functions):
            if function.address <= address < function.address + function.size:
                return function.build, function.elf_address + address - function.address
        return self.started, address


@dataclass(frozen=True, slots=True)
class Reloaded:
    """What one reload did."""

    edited: tuple[Key, ...]
    """The functions and constants that differ from those of the build loaded before."""
    added: tuple[Key, ...]
    """Those that the build loaded before does not have."""
    set_anew: tuple[Key, ...]
    """The variables that got their new initial value."""
    kept: tuple[Key, ...]
    """The variables with a new initial value that the game had set, and so keep theirs."""
    waiting: tuple[Key, ...]
    """The functions that the game is in the middle of, which run as they were until they
    are called again: main never is."""
    crash: CrashReportResponse | None
    """The crash the game goes on from, if it had crashed."""
    size: int
    """How many bytes of code and data went to the console."""
    seconds: float

    def __bool__(self) -> bool:
        return bool(self.edited or self.added or self.set_anew or self.kept)


@dataclass(frozen=True, slots=True)
class StartedOver:
    """What starting a game over did."""

    edited: tuple[Key, ...]
    """The functions and constants that differ from those of the build loaded before."""
    added: tuple[Key, ...]
    """Those that the build loaded before does not have."""
    variables: int
    """How many of the game's own variables start again with their initial value."""
    crash: CrashReportResponse | None
    """The crash the game was left in, if it had crashed."""
    size: int
    """How many bytes went to the console."""
    seconds: float
    """Until main ran again."""


class Reloader:
    """Reloads builds into the game at the other end of a connection."""

    def __init__(self, probe: Probe, builds: Builds, run: Run, started: Image) -> None:
        self._probe = probe
        self._builds = builds
        self._run = run
        self._started = started
        self._loaded = started

    @classmethod
    async def attach(
        cls, probe: Probe, title_id: int, *, build: Path | None = None, known: Path | None = None
    ) -> Reloader:
        """Finds out which build the game started from: one this host has installed or
        loaded, the one at build, or the one the caller knows it to be."""
        builds = Builds(title_id)
        info = await probe.live_info()
        run = load_run(builds, info.run)
        if run is not None:
            image = builds.read(run.started)
            loaded = builds.read(run.loaded)
            if image is not None and loaded is not None:
                reloader = cls(probe, builds, run, image)
                reloader._loaded = loaded
                return reloader
        for candidate in (known, build):
            if candidate is not None and candidate.exists():
                builds.keep(candidate)
        started = await builds.running(probe)
        if started is None:
            raise ReloadError(
                "the running game is none of the builds this host knows; install it with "
                "rc3ds install while its .elf is beside the .cia, or give --running OLD.elf"
            )
        _check_reloadable(started, "the running game")
        return cls(probe, builds, Run(info.run, started.digest, started.digest), started)

    @property
    def connection(self) -> Connection:
        return self._probe.connection

    @property
    def run(self) -> Run:
        return self._run

    @property
    def started(self) -> Image:
        """The build whose image the process has."""
        return self._started

    @property
    def loaded(self) -> Image:
        """The build whose functions run now."""
        return self._loaded

    @in_turn
    async def load(self, elf: Path, *, reset: Collection[str] = ()) -> Reloaded:
        """Makes the game run a build from its next frame on, and go on if it had crashed.

        Variables keep their values, but for those named in reset and those the game never
        set, which get the build's initial value.
        """
        began = time.perf_counter()
        self._catch_up()
        await self.give_back()
        asked = asyncio.gather(self._probe.live_info(), self._probe.crash_report())
        (info, crash), relink = await _meanwhile(asked, partial(self._compare, elf))
        new = relink.new
        if info.run != self._run.run:
            raise ReloadError("the game was started again meanwhile; reload once more")
        set_anew, kept = await self._sort_values(relink, reset)
        waiting: tuple[Key, ...] = ()
        size = 0
        if set_anew or new.digest != self._loaded.digest:
            plan = relink.plan(set_anew)
            waiting = await self._waiting(plan, info)
            size = await self._apply(plan, new, info) if plan else 0
        if crash is not None:
            await self._probe.resume_after_crash()
        self._loaded = new
        return Reloaded(
            edited=relink.edited,
            added=relink.added,
            set_anew=set_anew,
            kept=kept,
            waiting=waiting,
            crash=crash,
            size=size,
            seconds=time.perf_counter() - began,
        )

    @in_turn
    async def start_over(self, elf: Path | None = None, *, paused: bool = False) -> StartedOver:
        """Runs a build from its beginning, in the process of the game that runs: the one
        that runs already, unless it is given another."""
        began = time.perf_counter()
        self._catch_up()
        await self.give_back()
        asked = asyncio.gather(self._probe.live_info(), self._probe.crash_report())
        (info, crash), relink = await _meanwhile(
            asked, partial(self._compare, elf, starts_over=True)
        )
        new = relink.new
        if info.run != self._run.run:
            raise ReloadError("the game was started again meanwhile; try once more")
        stage = partial(stage_start, relink.plan(), info=info)
        staged = await self._write(stage, new, starts_over=True)
        await self._probe.restart_game(
            GameRestartRequest(
                copies=staged.copies_at,
                copy_count=len(staged.copies),
                constructors=staged.constructors_at,
                constructor_count=len(staged.linked.constructors),
                paused=int(paused),
            )
        )
        await self._wait_for_start(info.starts)
        self._loaded = new
        return StartedOver(
            edited=relink.edited,
            added=relink.added,
            variables=len(relink.own.variables) if relink.own else 0,
            crash=crash,
            size=len(staged.data),
            seconds=time.perf_counter() - began,
        )

    @property
    def leftovers(self) -> Leftovers:
        return Leftovers(_run_path(self._builds, self._run.run).with_suffix(_LEFT))

    async def give_back(self) -> None:
        """Puts the instructions back that a program had taken the place of when it ended. For
        whoever is at work on the game alone."""
        left = self.leftovers.instructions
        if not left:
            return
        size = arm.WORD_SIZE
        place = await self.lend(struct.pack(f"<{len(left)}I", *left.values()))
        await self._probe.patch_memory(
            [MemoryCopy(at, place + index * size, size) for index, at in enumerate(left)]
        )
        self.leftovers.forget()

    def _catch_up(self) -> None:
        """Another program may have reloaded the game since."""
        run = load_run(self._builds, self._run.run)
        loaded = None if run is None else self._builds.read(run.loaded)
        if run is not None and loaded is not None:
            self._run, self._loaded = run, loaded

    def _compare(self, elf: Path | None, *, starts_over: bool = False) -> Relink:
        new = self._loaded if elf is None else self._builds.keep(elf)
        _check_reloadable(new, str(elf or new.path))
        dwarf = Dwarf.read(new.path)
        own = ownership.of(new, dwarf) if starts_over else None
        probes = ownership.is_the_probes(dwarf)
        return Relink(self._started, new, self._loaded, self._run.running, own, probes)

    async def lend(self, data: bytes) -> int:
        """Puts data in the game's memory, where it stays until the next reload."""
        arena = self._run.arena
        if len(data) > arena.free:
            arena = await self._reserve(max(ARENA_SIZE, len(data)))
            self._run = replace(self._run, arena=arena)
            save_run(self._builds, self._run)
        await self._probe.write_memory(arena.next, data)
        return arena.next

    async def room_for_hooks(self, size: int) -> int:
        """Where the game has size bytes for the profiler, which later calls give again."""
        if size > self._run.hooks.size:
            self._run = replace(self._run, hooks=await self._reserve(size))
            save_run(self._builds, self._run)
        return self._run.hooks.address

    async def _wait_for_start(self, starts: int) -> None:
        deadline = time.monotonic() + _MOST_SECONDS_TO_END
        while (await self._probe.live_info()).starts == starts:
            if time.monotonic() > deadline:
                raise ReloadError(
                    "the game has not left its main loop: it must return from main once "
                    "aptMainLoop returns false"
                )
            await asyncio.sleep(_START_POLL)

    async def _sort_values(
        self, relink: Relink, reset: Collection[str]
    ) -> tuple[tuple[Key, ...], tuple[Key, ...]]:
        """Of the variables that start with another value now, those to set and those to keep."""
        named = _variables_named(relink, reset)
        digests = await asyncio.gather(*(self._digest(value) for value in relink.new_values))
        untouched = {
            value.key
            for value, digest in zip(relink.new_values, digests, strict=True)
            if digest == value.initial
        }
        kept = {value.key for value in relink.new_values} - untouched - named
        return tuple(sorted(untouched | named)), tuple(sorted(kept))

    async def _digest(self, value: NewValue) -> int:
        return await self._probe.digest_memory(value.address, value.size)

    async def _waiting(self, plan: Plan, info: LiveInfoResponse) -> tuple[Key, ...]:
        """The functions to replace that the game's main loop is in, or was called from."""
        replaced = {item.key for item in plan.replaced}
        if not replaced or info.stack_size == 0:
            return ()
        stack = await self._probe.read_memory(info.stack, info.stack_size & ~3)
        words = [info.loop, *(word for (word,) in struct.iter_unpack("<I", stack))]
        active = {item.key for word in words if (item := self._started.caller(word)) is not None}
        return tuple(sorted(active & replaced))

    async def _apply(self, plan: Plan, new: Image, info: LiveInfoResponse) -> int:
        staged = await self._write(partial(stage_patch, plan, info=info), new)
        await self._probe.patch_memory(staged.copies)
        return len(staged.data)

    async def _write(
        self, stage: Callable[[int], Staged], new: Image, *, starts_over: bool = False
    ) -> Staged:
        """Puts a part of a new build in the arena, and remembers that it is there."""
        arena = self._run.arena
        staged = stage(arena.next)
        size = len(staged.data)
        if size > arena.free:
            homes = self._run.running.variables.values()
            again = arena.from_its_start(size, homes) if starts_over else None
            arena = again or await self._reserve(max(ARENA_SIZE, size))
            staged = stage(arena.next)
        if staged.data:
            await self._probe.write_memory(arena.next, staged.data)
        linked = staged.linked
        self._run = replace(
            self._run,
            loaded=new.digest,
            running=linked.running,
            arena=arena.after(len(linked.blob), starts_over=starts_over),
            functions=self._run.functions
            + tuple(
                Function(address, item.size, new.digest, item.address)
                for address, item in linked.code
            ),
        )
        save_run(self._builds, self._run)
        return staged

    async def _reserve(self, size: int) -> Arena:
        return Arena(await self._probe.reserve_memory(size), size)


async def _meanwhile(
    asked: asyncio.Future[AnswerT], work: Callable[[], DoneT]
) -> tuple[AnswerT, DoneT]:
    """Does some work while the console answers."""
    await asyncio.sleep(0)
    try:
        done = work()
    except BaseException:
        asked.cancel()
        raise
    return await asked, done


def describe(done: Reloaded) -> str:
    lines = []
    if done.edited or done.added:
        lines.append(f"reloaded: {_differences(done.edited, done.added)}")
    if done.set_anew:
        lines.append(f"set anew {_names(done.set_anew)}")
    if done.kept:
        lines.append(
            f"kept {_names(done.kept)} as the game had set them; --reset NAME gives one "
            "its new initial value"
        )
    if not lines:
        lines.append("nothing changed")
    if done.waiting:
        lines.append(
            f"{_names(done.waiting)} runs on as it was until it is called again: what changed "
            "there needs rc3ds run, which starts the game over"
        )
    if done.crash is not None:
        lines.append("the game had crashed, and goes on from the start of that frame")
    lines[0] += f" ({done.size} bytes in {done.seconds * 1000:.0f} ms)"
    return "\n".join(lines)


def describe_start(done: StartedOver) -> str:
    changed = _differences(done.edited, done.added) or "the same build"
    crash = ", out of its crash" if done.crash is not None else ""
    return (
        f"the game starts over{crash}: {changed} "
        f"({done.size} bytes in {done.seconds * 1000:.0f} ms)"
    )


def _differences(edited: Sequence[Key], added: Sequence[Key]) -> str:
    """What changed and what is new, those that libraries bring last."""
    parts = [f"changed {_names(edited)}"] if edited else []
    if added:
        parts.append(f"added {_names(sorted(added, key=lambda key: key.name.startswith('_')))}")
    return ", ".join(parts)


def _names(keys: Sequence[Key]) -> str:
    shown = ", ".join(str(key) for key in keys[:_MOST_NAMES])
    return shown + (f" and {len(keys) - _MOST_NAMES} more" if len(keys) > _MOST_NAMES else "")


async def builds_of(elf: Path) -> AsyncIterator[Path]:
    """The path each time a new build has been written there whole, starting with any now."""
    seen = None
    while True:
        try:
            status = elf.stat()
            stamp = (status.st_mtime_ns, status.st_size, status.st_ino)
        except FileNotFoundError:
            stamp = None
        if stamp is not None and stamp != seen and _is_whole(elf):
            seen = stamp
            yield elf
        await asyncio.sleep(_WATCH_SECONDS)


def _is_whole(elf: Path) -> bool:
    """The linker writes the file piece by piece."""
    try:
        Image.read(elf)
    except (ImageError, IndexError, ValueError):
        return False
    return True


def _check_reloadable(image: Image, name: str) -> None:
    if RELOADABLE not in image.labels:
        raise ReloadError(
            f"{name} was not compiled to be changed while it runs: include probe.mk in its "
            "Makefile, without RC3DS_RELOAD := no, and build it again from clean"
        )


def _variables_named(relink: Relink, names: Collection[str]) -> set[Key]:
    found = {
        item.key
        for item in relink.new.items
        if item.kind is Kind.VARIABLE and str(item.key) in names and _keeps(relink, item)
    }
    missing = set(names) - {str(key) for key in found}
    if missing:
        raise ReloadError(
            f"the running game has no variable {', '.join(sorted(missing))} of the same size"
        )
    return found


def _keeps(relink: Relink, item: Item) -> bool:
    home = relink.variable_home(item)
    return home is not None and home.size == item.size


def load_run(builds: Builds, run: int) -> Run | None:
    """What reloads left in a run of the game, if this host did any."""
    try:
        return _run_from_json(json.loads(_run_path(builds, run).read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return None


def save_run(builds: Builds, run: Run) -> None:
    path = _run_path(builds, run.run)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, delete=False, encoding="utf-8"
    ) as temporary:
        json.dump(_run_to_json(run), temporary)
    Path(temporary.name).replace(path)
    runs = sorted(path.parent.glob("run-*.json"), key=lambda each: each.stat().st_mtime)
    for old in runs[:-_MOST_RUNS]:
        old.unlink(missing_ok=True)
        old.with_suffix(_LEFT).unlink(missing_ok=True)


def _run_path(builds: Builds, run: int) -> Path:
    return builds.directory / f"run-{run:016x}.json"


def _run_to_json(run: Run) -> dict[str, Any]:
    running = run.running
    return {
        "run": run.run,
        "started": run.started,
        "loaded": run.loaded,
        "islands": [[*astuple(key), number] for key, number in running.islands.items()],
        "replaced": [astuple(key) for key in sorted(running.replaced)],
        "variables": [
            [*astuple(key), *astuple(placed)] for key, placed in running.variables.items()
        ],
        "written": [[*astuple(key), digest] for key, digest in running.written.items()],
        "arena": astuple(run.arena),
        "functions": [astuple(function) for function in run.functions],
        "hooks": astuple(run.hooks),
    }


def _run_from_json(data: Mapping[str, Any]) -> Run:
    return Run(
        run=data["run"],
        started=data["started"],
        loaded=data["loaded"],
        running=Running(
            islands={Key(*key): number for *key, number in data["islands"]},
            replaced=frozenset(Key(*key) for key in data["replaced"]),
            variables={
                Key(*key): Placed(address, size) for *key, address, size in data["variables"]
            },
            written={Key(*key): digest for *key, digest in data["written"]},
        ),
        arena=Arena(*data["arena"]),
        functions=tuple(Function(*function) for function in data["functions"]),
        hooks=Arena(*data["hooks"]),
    )
