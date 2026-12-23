"""Finds out where a running game's time goes, function by function, without building it
again: it hooks its functions, has it run some frames, and takes the hooks out.

With a recording, the frames may be ones that the game already ran, such as the slowest.
"""

from __future__ import annotations

import asyncio
import contextlib
import struct
from collections.abc import AsyncIterator, Collection, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePath

from rc3ds import arm, calls, recording, running_code
from rc3ds.calls import Frame, HookCost
from rc3ds.dwarf import Dwarf
from rc3ds.hooks import (
    MOST_MARK_SIZE,
    MOST_SIZE,
    Code,
    Hooks,
    Place,
    lay_out,
    writing_places,
)
from rc3ds.image import Image, Item, Key, Kind, Mode
from rc3ds.leftovers import Leftovers
from rc3ds.probe import FrameStalledError, Probe
from rc3ds.protocol.messages import LiveInfoResponse, ProfileStartResponse, RecorderMode
from rc3ds.relink import ISLAND_SIZE
from rc3ds.reload import Reloader
from rc3ds.turns import in_turn

DEFAULT_FRAMES = 30
DEFAULT_RECORDED_FRAMES = 1
DEFAULT_ROOM = 1 << 20
"""How much of the game's memory the trace may take: 131,072 events, two for each call."""
_EVENT_SIZE = 8
WRAPPED = "__wrap_"
_NOT_HOOKED = {"aptMainLoop", "setjmp", "longjmp"}
"""The main loop is known without a hook, and the others keep the return address that they
are given, which a hook changes."""


class ProfileError(Exception):
    """There is nothing to profile; the message says why."""


@dataclass(frozen=True, slots=True)
class Name:
    """What a function is called, and where its source is when that is known."""

    function: str
    place: str = ""


_WAITING = Name("waiting", "for the GPU, the display or the system")


@dataclass(frozen=True, slots=True)
class Profile:
    frames: tuple[Frame, ...]
    names: tuple[Name, ...]
    """By the numbers that the calls have; the first is the main loop."""
    keys: tuple[Key, ...]
    """Of the functions that have the numbers from 1 on."""
    build: Image
    """The build that the game runs."""
    loop: Key | None
    """The function with the main loop."""
    marks: tuple[Place, ...]
    """By the numbers of the marks, from the first on."""
    vague: frozenset[Key]
    """Functions to mark that write to memory in places without a mark too."""
    left_out: tuple[str, ...]
    """The functions that could not be hooked."""
    lost: int
    """How many events found no room."""
    crashed: bool
    came_from: int | None
    """The frame the game was in, and is again, when others were profiled."""

    def name(self, function: int) -> Name:
        return _WAITING if function == calls.WAIT else self.names[function]


@in_turn
async def profile(
    probe: Probe,
    title_id: int,
    *,
    frames: int | None = None,
    at: int | None = None,
    known: Path | None = None,
    room: int = DEFAULT_ROOM,
    watch: tuple[int, int] = (0, 0),
    mark: Collection[Key] = (),
) -> Profile:
    """Profiles the next frames of the game, or those from a recorded one on. The game then
    goes on from where it was, and runs if it ran. The frames tell the changes of the memory
    whose address and size watch gives, and at which store or call of the functions to mark
    each was."""
    if frames is None:
        frames = DEFAULT_FRAMES if at is None else DEFAULT_RECORDED_FRAMES
    reloader = await Reloader.attach(probe, title_id, known=known)
    await reloader.give_back()
    async with _held(probe, at) as (first, came_from):
        functions = await _code(probe, reloader)
        info = await probe.live_info()
        trace = await probe.start_profile(room, watch)
        places, vague = _places(reloader.loaded, functions, mark)
        hooks = await _put_beside(probe, reloader, info, trace, functions, places)
        crashed = await _run_hooked(probe, hooks, frames, reloader.leftovers)
        taken = await probe.stop_profile()
        events = await probe.read_memory(trace.events, taken.count * _EVENT_SIZE)
    cost = HookCost(trace.hook_inside, trace.hook_outside)
    return Profile(
        frames=tuple(calls.read(events, first, cost, watch[1])),
        names=(Name("main loop"), *await _names(probe, title_id, hooks.hooked)),
        keys=tuple(code.key for code in hooks.hooked),
        build=reloader.loaded,
        loop=next((code.key for code in functions if info.loop in code), None),
        marks=hooks.marked,
        vague=vague | {place.code.key for place in hooks.unmarked},
        left_out=tuple(str(key) for key in hooks.left_out),
        lost=taken.lost,
        crashed=crashed,
        came_from=came_from,
    )


async def slowest_frame(probe: Probe) -> int:
    """Of the frames recorded, the one that kept the CPU busy for longest."""
    status = await probe.recording_status()
    if status.mode is RecorderMode.OFF:
        raise ProfileError("the game is not being recorded, so no earlier frame is known")
    slowest = await probe.slowest_frame(status.first, status.last)
    if slowest.timed == 0:
        raise ProfileError("no recorded frame was timed; let the game run for a while first")
    return slowest.frame


@contextlib.asynccontextmanager
async def _held(probe: Probe, at: int | None) -> AsyncIterator[tuple[int, int | None]]:
    """Holds the game at the frame it is in or at a recorded one, and gives that frame with
    the one it came from. Then takes it back there, and lets it run if it did."""
    if at is not None:
        await _check_recorded(probe, at)
        async with recording.excursion(probe) as now:
            yield (await recording.rewind(probe, to=at)).frame, now
        return
    if await probe.crash_report() is not None:
        raise ProfileError("the game has crashed; profile a recorded frame, or start it over")
    free = await probe.runs_freely()
    try:
        yield (await probe.pause()).frame, None
    finally:
        if free and await probe.crash_report() is None:
            await probe.resume()


async def _check_recorded(probe: Probe, frame: int) -> None:
    status = await probe.recording_status()
    if status.mode is RecorderMode.OFF:
        raise ProfileError("the game is not being recorded, so it cannot go back to a frame")
    if not status.first <= frame <= status.last:
        raise ProfileError(
            f"frame {frame} is not recorded: the recording has {status.first} to {status.last}"
        )


async def _code(probe: Probe, reloader: Reloader) -> list[Code]:
    """The functions to hook, as the game has them now."""
    moved = reloader.run.moved()
    started = {item.key: item for item in reloader.started.items}
    here, elsewhere = [], []
    for item in functions_of(reloader.loaded):
        if item.address in moved:
            elsewhere.append((item, moved[item.address]))
        elif (own := started.get(item.key)) is not None and own.kind is Kind.FUNCTION:
            data = reloader.started.read_bytes(own.address, own.size)
            here.append(Code(own.key, own.address, data))
    read = await asyncio.gather(
        *(probe.read_memory(address, item.size) for item, address in elsewhere)
    )
    there = [
        Code(item.key, address, data) for (item, address), data in zip(elsewhere, read, strict=True)
    ]
    if not here and not there:
        raise ProfileError("the running game has no function of its own to profile")
    return there + here


def functions_of(image: Image) -> list[Item]:
    """The game's own functions, and those of libraries that they call."""
    units = [unit for unit in Dwarf.read(image.path).units if unit.is_the_games]
    starts = {address for unit in units for address in unit.functions()}
    own = [item for item in image.items if item.kind is Kind.FUNCTION and item.address in starts]
    known = {item.address for item in own}
    called = [item for item in _called(image, own) if item.address not in known]
    return [item for item in [*own, *called] if image.mode_at(item.address) is Mode.ARM]


def _called(image: Image, own: Sequence[Item]) -> list[Item]:
    """The functions that the game's code branches to, those that the probe stands before
    behind it, in the order of their addresses."""
    by_name = {item.key.name: item for item in image.items if item.kind is Kind.FUNCTION}
    found = {}
    for item in own:
        for _, target in branches(image, item):
            function = image.item_at(target)
            if function is None or function.address != target:
                continue
            function = by_name.get(function.key.name.removeprefix(WRAPPED), function)
            if _may_be_hooked(function.key.name):
                found[function.address] = function
    return [found[address] for address in sorted(found)]


def branches(image: Image, item: Item) -> Iterator[tuple[int, int]]:
    """Where a function goes to code outside it, and the address it goes to."""
    code = image.read_bytes(item.address, item.size & -arm.WORD_SIZE)
    for index, (word,) in enumerate(struct.iter_unpack("<I", code)):
        if arm.is_a_branch(word):
            place = item.address + index * arm.WORD_SIZE
            target = arm.branch_target(place, word)
            if not item.address <= target < item.end:
                yield place, target


def _may_be_hooked(name: str) -> bool:
    """The compiler's own helpers, which start with an underscore, keep to other rules than
    functions do about the registers they change."""
    return name not in _NOT_HOOKED and (not name.startswith("_") or name.startswith("_Z"))


def _places(
    build: Image, functions: Sequence[Code], wanted: Collection[Key]
) -> tuple[list[Place], frozenset[Key]]:
    """Where the functions wanted may write to memory, and those that do so elsewhere too."""
    places: list[Place] = []
    vague = set()
    for code in functions:
        if code.key in wanted:
            modes = partial(_is_arm, build, build.by_key[code.key].address)
            own, every = writing_places(code, modes)
            places += own
            if not every:
                vague.add(code.key)
    return places, frozenset(vague)


def _is_arm(build: Image, start: int, offset: int) -> bool:
    return build.mode_at(start + offset) is Mode.ARM


async def _put_beside(
    probe: Probe,
    reloader: Reloader,
    info: LiveInfoResponse,
    trace: ProfileStartResponse,
    functions: Sequence[Code],
    places: Sequence[Place],
) -> Hooks:
    """Writes all that the hooks take but the jumps that lead to them."""
    size = MOST_SIZE * len(functions) + MOST_MARK_SIZE * len(places)
    address = await reloader.room_for_hooks(size)
    taken = len(reloader.run.running.islands)
    islands = info.islands + taken * ISLAND_SIZE
    free = info.islands_size // ISLAND_SIZE - taken
    hooks = lay_out(functions, trace.enter, address, islands, free, places=places, mark=trace.mark)
    await probe.write_memory(address, hooks.data)
    await probe.write_memory(islands, hooks.islands)
    return hooks


async def _run_hooked(probe: Probe, hooks: Hooks, frames: int, leftovers: Leftovers) -> bool:
    """Returns whether the game crashed on the way."""
    leftovers.note(hooks.instructions)
    try:
        await probe.patch_memory(hooks.put_in)
        await probe.step(frames)
    except FrameStalledError:
        if await probe.crash_report() is None:
            raise
        return True
    finally:
        await probe.patch_memory(hooks.take_out)
        leftovers.forget()
    return False


async def _names(probe: Probe, title_id: int, functions: Sequence[Code]) -> list[Name]:
    code = await running_code.of(probe, title_id)
    places = {} if code is None else code.places(function.address for function in functions)
    names = []
    for function in functions:
        found = places.get(function.address, ())
        place = found[-1] if found else None
        if place is None or place.function is None:
            names.append(Name(str(function.key)))
        elif place.file is None:
            names.append(Name(place.function))
        else:
            line = "" if place.line is None else f":{place.line}"
            names.append(Name(place.function, f"{PurePath(place.file).name}{line}"))
    return names
