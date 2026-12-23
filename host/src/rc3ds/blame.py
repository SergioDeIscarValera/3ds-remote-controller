"""Finds out who changed a variable of a recorded game: the frame, the function and the line.

The game runs the frame that changed it twice more. The first time its functions are hooked,
and the probe looks at the variable each time one is entered or left, which tells the
function. The second time each store and each call of that function is marked too.
"""

from __future__ import annotations

import contextlib
import itertools
import struct
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePath

from rc3ds import arm, calls, profiler, recording, registers, symbols
from rc3ds.calls import Change
from rc3ds.cpp_names import readable
from rc3ds.image import Image, Key, Mode
from rc3ds.probe import Probe
from rc3ds.profiler import Name, Profile
from rc3ds.symbols import Place
from rc3ds.turns import in_turn
from rc3ds.variables import Difference, Variables

MOST_SIZE = 256
"""How many bytes the probe looks at."""
_MOST_WRITES = 8
_MOST_ORIGINS = 3
_MOST_VALUES = 3


class BlameError(Exception):
    """The variable cannot be watched; the message says why."""


@dataclass(frozen=True, slots=True)
class Write:
    """One change of the variable."""

    changes: tuple[Difference, ...]
    function: Name
    callers: tuple[str, ...]
    """The function's own first."""
    after: str | None = None
    """What the function had called last."""
    before: str | None = None
    """What it called next."""
    lines: tuple[Place, ...] = ()
    """Where in the source, the innermost inlined function first; none when it is not known."""
    by_calling: str | None = None
    """The function called there that made the change, when it was not the line itself."""
    worked_out_in: tuple[Place, ...] = ()
    """The other lines that the value may come from: the compiler may put it off to write it."""


@dataclass(frozen=True, slots=True)
class Blame:
    """Who changed a variable last."""

    variable: str
    frame: int
    changes: tuple[Difference, ...]
    """All that the frame changed of it."""
    writes: tuple[Write, ...]
    """In the order they were made; none when no function of the main thread made it."""
    came_from: int
    """The frame the game was in, and is again."""
    build: Path | None = None
    """The ELF of the build that runs."""


@in_turn
async def blame(
    probe: Probe, title_id: int, expression: str, *, known: Path | None = None
) -> Blame:
    """Finds who changed a variable last, before the frame the game is in."""
    variables = await Variables.of(probe, title_id, known=known)
    async with recording.excursion(probe) as now:
        place = await variables.find(expression)
        size = variables.size_of(place)
        if not 0 < size <= MOST_SIZE:
            raise BlameError(
                f"{expression} takes {size} bytes, and at most {MOST_SIZE} can be watched; name "
                "one of its members"
            )
        change = await recording.find_change(probe, variables, expression)
        frame = change.held.frame
        content = await probe.read_memory(place.address, size)
        watch = (place.address, size)
        profile = partial(
            profiler.profile, probe, title_id, frames=1, at=frame, known=known, watch=watch
        )
        done = await _look_closely(profile)
        contents = [content, *(each.content for each in _changes(done))]
        steps = [
            tuple(await variables.differences(place, before, after))
            for before, after in itertools.pairwise(contents)
        ]
        whole = await variables.differences(place, content, contents[-1])
    return Blame(
        variable=expression,
        frame=frame,
        changes=tuple(whole) or (Difference("", change.before, change.after),),
        writes=tuple(_writes(done, steps)),
        came_from=now,
        build=done.build.path,
    )


async def writers(
    probe: Probe, title_id: int, frame: int, watch: tuple[int, int], *, known: Path | None = None
) -> set[int]:
    """The stores and the calls with which a recorded frame changes the memory whose address and
    size watch gives, by their addresses in the build. Not all may be known."""
    done = await _look_closely(
        partial(profiler.profile, probe, title_id, frames=1, at=frame, known=known, watch=watch)
    )
    return {site for change in _changes(done) if (site := _site(done, change)) is not None}


async def _look_closely(profile: Callable[..., Awaitable[Profile]]) -> Profile:
    """Profiles twice: the second time with all marked that the functions write which changed
    what is watched the first."""
    done = await profile()
    suspects = {key for each in _changes(done) if (key := _function_of(done, each))}
    if not suspects:
        return done
    closer = await profile(mark=suspects)
    return closer if _ends_alike(closer, done) else done


def _changes(profile: Profile) -> list[Change]:
    return [change for frame in profile.frames for change in frame.changes]


def _ends_alike(closer: Profile, done: Profile) -> bool:
    """Whether a closer look saw the variable end as the first one did, and so all that
    changed it. It may well see more changes, of less each."""
    after, before = _changes(closer), _changes(done)
    return bool(after) and after[-1].content == before[-1].content


def _function_of(profile: Profile, change: Change) -> Key | None:
    number = change.within.function
    if number == calls.MAIN_LOOP:
        return profile.loop
    return None if number == calls.WAIT else profile.keys[number - 1]


def _writes(profile: Profile, steps: Sequence[tuple[Difference, ...]]) -> Iterator[Write]:
    """Without those that leave it as it was, as when a part of its bytes is not its own."""
    changes = _changes(profile)
    sites = [_site(profile, change) for change in changes]
    origins = {site: _origins(profile.build, site) for site in sites if site is not None}
    lines = _lines(profile.build, [*origins, *(each for some in origins.values() for each in some)])
    for change, site, step in zip(changes, sites, steps, strict=True):
        if step:
            yield Write(
                changes=step,
                function=profile.name(change.within.function),
                callers=tuple(profile.name(each).function for each in reversed(change.callers)),
                after=_name(profile, change.after),
                before=_name(profile, change.before),
                lines=() if site is None else lines.get(site, ()),
                by_calling=None if site is None else _called(profile.build, site),
                worked_out_in=() if site is None else _others(lines, site, origins[site]),
            )


def _name(profile: Profile, function: int | None) -> str | None:
    return None if function is None else profile.name(function).function


def _site(profile: Profile, change: Change) -> int | None:
    """The address in the build of the store or the call that made a change."""
    key = _function_of(profile, change)
    if key is None or key in profile.vague:
        return None
    start = profile.build.by_key[key].address
    if change.mark is not None:
        place = profile.marks[change.mark - calls.FIRST_MARK]
        return start + place.offset if place.code.key == key else None
    first = profile.build.word(start)
    begins_here = change.within.function != calls.MAIN_LOOP and not change.within.goes_on
    is_the_first = begins_here and change.calls_before == 0 and bool(profile.marks)
    return start if is_the_first and first is not None and arm.is_a_store(first) else None


def _lines(build: Image, sites: Sequence[int]) -> Mapping[int, tuple[Place, ...]]:
    try:
        return symbols.locate(build.path, sites)
    except symbols.SymbolsError:
        return {}


def _others(
    lines: Mapping[int, tuple[Place, ...]], site: int, origins: Sequence[int]
) -> tuple[Place, ...]:
    """The lines of the origins that are not the line of the site, each once."""
    known = [lines[origin][0] for origin in origins if lines.get(origin)]
    here = lines[site][0] if lines.get(site) else None
    return tuple(dict.fromkeys(place for place in known if place != here and place.line))


def _origins(build: Image, site: int) -> tuple[int, ...]:
    """Where the function worked out what the store at site writes: rather than where it read
    it from memory, if both may be."""
    function = build.item_at(site)
    if function is None or not arm.is_a_store(build.word(site) or 0):
        return ()
    data = build.read_bytes(function.address, function.size & -arm.WORD_SIZE)
    code = [word for (word,) in struct.iter_unpack("<I", data)]

    def is_code(index: int) -> bool:
        return build.mode_at(function.address + index * arm.WORD_SIZE) is Mode.ARM

    place = (site - function.address) // arm.WORD_SIZE
    found = sorted(registers.origins(code, place, is_code))
    worked_out = [index for index in found if not arm.is_a_load(code[index])]
    return tuple(function.address + index * arm.WORD_SIZE for index in worked_out or found)


def _called(build: Image, site: int) -> str | None:
    instruction = build.word(site)
    if instruction is None or not (arm.is_a_call(instruction) or arm.is_a_jump(instruction)):
        return None
    if not arm.is_a_branch(instruction):
        return "a function pointer"
    function = build.item_at(arm.branch_target(site, instruction))
    return None if function is None else readable(function.key.name.removeprefix(profiler.WRAPPED))


def describe(blame: Blame) -> str:
    whole = "" if blame.changes[0].name else f" {_from_to(blame.changes[0])}"
    lines = [f"frame {blame.frame} changes {blame.variable}{whole}"]
    shown = blame.writes[-_MOST_WRITES:]
    if len(shown) < len(blame.writes):
        lines.append(f"  {len(blame.writes) - len(shown)} earlier writes, then")
    tells_each = len(blame.writes) > 1 or not whole
    for write, following in itertools.zip_longest(shown, shown[1:]):
        lines.append(f"  {_values(write) if tells_each else ''}in {_where(write)}")
        lines += _source(write, blame.build)
        if following is None or _callers(following) != _callers(write):
            lines.append(f"    called by {' < '.join(_callers(write))}")
    if not blame.writes:
        lines.append(
            "  by none of the functions of the game's main thread: another thread did, or the "
            "system"
        )
    lines.append(f"the game is back at frame {blame.came_from}")
    return "\n".join(lines)


def _from_to(change: Difference) -> str:
    return f"from {change.was} to {change.became}"


def _values(write: Write) -> str:
    told = [f"{each.name} {_from_to(each)}".strip() for each in write.changes[:_MOST_VALUES]]
    more = len(write.changes) - len(told)
    return ", ".join([*told, f"and {more} more"] if more else told) + " "


def _where(write: Write) -> str:
    if write.lines:
        calling = "" if write.by_calling is None else f", by calling {write.by_calling}"
        return f"{_place(write.lines[0])}{calling}"
    parts = [write.function.function]
    if write.function.place:
        parts.append(write.function.place)
    if write.after is not None:
        parts.append(f"after it called {write.after}")
    if write.before is not None:
        parts.append(f"before it called {write.before}")
    return ", ".join(parts)


def _source(write: Write, build: Path | None) -> Iterator[str]:
    """The lines of the write and of its value, as far as they are known."""
    for place in write.lines[:1]:
        yield from _source_line(place, build)
    for place in write.worked_out_in[:_MOST_ORIGINS]:
        yield f"    with the value from {_place(place)}"
        yield from _source_line(place, build)


def _callers(write: Write) -> tuple[str, ...]:
    return (*map(_place, write.lines[1:]), *write.callers)


def _place(place: Place) -> str:
    if place.file is None:
        return place.function or "code without a name"
    line = "" if place.line is None else f":{place.line}"
    return f"{place.function}, {PurePath(place.file).name}{line}"


def _source_line(place: Place, build: Path | None) -> Iterator[str]:
    """The line as it was built: none if its file changed later."""
    if build is None or place.file is None or place.line is None:
        return
    source = Path(place.file)
    with contextlib.suppress(OSError):
        if source.stat().st_mtime <= build.stat().st_mtime:
            lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
            yield from (f"      {line.strip()}" for line in lines[place.line - 1 : place.line])
