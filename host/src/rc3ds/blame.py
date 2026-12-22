"""Finds out who changed a variable of a recorded game: the frame, the function, and between
which of its calls. The game runs that frame once more, with its functions hooked, and the
probe looks at the variable each time one is entered or left.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from rc3ds import profiler, recording, symbols
from rc3ds.probe import Probe
from rc3ds.profiler import Name, Profile
from rc3ds.variables import Variables

MOST_SIZE = 256
"""How many bytes the probe looks at."""
_MOST_WRITES = 8


class BlameError(Exception):
    """The variable cannot be watched; the message says why."""


@dataclass(frozen=True, slots=True)
class CallMade:
    """A call that the function made beside the change."""

    function: str
    line: int | None
    """In the function's file, when only one of its lines calls that function."""


@dataclass(frozen=True, slots=True)
class Write:
    """One change of the variable."""

    value: str
    function: Name
    callers: tuple[str, ...]
    """The function's own first."""
    after: CallMade | None
    before: CallMade | None


@dataclass(frozen=True, slots=True)
class Blame:
    """Who changed a variable last."""

    variable: str
    frame: int
    was: str
    became: str
    writes: tuple[Write, ...]
    """In the order they were made; none when no function of the main thread made it."""
    came_from: int
    """The frame the game was in, and is again."""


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
        watch = (place.address, size)
        done = await profiler.profile(probe, title_id, frames=1, known=known, watch=watch)
        contents = [each.content for frame in done.frames for each in frame.changes]
        values = [await variables.text_of(place, content) for content in contents]
    return Blame(
        variable=expression,
        frame=change.held.frame,
        was=change.before,
        became=change.after,
        writes=tuple(_writes(done, change.before, values)),
        came_from=now,
    )


def _writes(profile: Profile, was: str, values: Iterable[str]) -> Iterator[Write]:
    """Without those that leave it as it was, as when a part of its bytes is not its own."""
    calls_made = _CallsMade(profile)
    changes = [each for frame in profile.frames for each in frame.changes]
    for change, value in zip(changes, values, strict=True):
        if value != was:
            function = change.within.function
            yield Write(
                value=value,
                function=profile.name(function),
                callers=tuple(profile.name(each).function for each in reversed(change.callers)),
                after=calls_made.by(function, change.after),
                before=calls_made.by(function, change.before),
            )
        was = value


class _CallsMade:
    """Tells the lines where the game's functions call one another."""

    def __init__(self, profile: Profile) -> None:
        self._profile = profile

    def by(self, caller: int, called: int | None) -> CallMade | None:
        if called is None:
            return None
        return CallMade(self._profile.name(called).function, self._line(caller, called))

    def _line(self, caller: int, called: int) -> int | None:
        keys, build = self._profile.keys, self._profile.build
        if not (0 < caller <= len(keys) and 0 < called <= len(keys)):
            return None
        sites = [
            site
            for site, target in profiler.branches(build, build.by_key[keys[caller - 1]])
            if (item := build.item_at(target)) is not None
            and item.key.name.removeprefix(profiler.WRAPPED) == keys[called - 1].name
        ]
        try:
            places = symbols.locate(build.path, sites)
        except symbols.SymbolsError:
            return None
        lines = {places[site][-1].line for site in sites if places.get(site)}
        return lines.pop() if len(lines) == 1 else None


def describe(blame: Blame) -> str:
    lines = [f"frame {blame.frame} changes {blame.variable} from {blame.was} to {blame.became}"]
    shown = blame.writes[-_MOST_WRITES:]
    if len(shown) < len(blame.writes):
        lines.append(f"  {len(blame.writes) - len(shown)} earlier changes in that frame, then")
    for write in shown:
        lines += _describe_write(write, tell_the_value=len(blame.writes) > 1)
    if not blame.writes:
        lines.append(
            "  by none of the functions of the game's main thread: another thread did, or the "
            "system"
        )
    lines.append(f"the game is back at frame {blame.came_from}")
    return "\n".join(lines)


def _describe_write(write: Write, *, tell_the_value: bool) -> Iterator[str]:
    value = f"to {write.value} " if tell_the_value else ""
    parts = [f"  {value}in {write.function.function}"]
    if write.function.place:
        parts.append(write.function.place)
    if write.after is not None:
        parts.append(f"after it called {_describe_call(write.after)}")
    if write.before is not None:
        parts.append(f"before it called {_describe_call(write.before)}")
    yield ", ".join(parts)
    if write.callers:
        yield f"    called by {' < '.join(write.callers)}"


def _describe_call(call: CallMade) -> str:
    return call.function if call.line is None else f"{call.function} in line {call.line}"
