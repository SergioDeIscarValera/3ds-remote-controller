"""What a game's functions took in some of its frames, from the trace of when each was
entered and left.
"""

from __future__ import annotations

import itertools
import struct
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

TICKS_PER_SECOND = 268_111_856
"""The clock of the console's ARM11, which every model counts at the same rate."""
MAIN_LOOP = 0
"""The function that is left as a frame starts and entered as it ends."""
WAIT = 0x7FFFFFFF
"""Not a function: the game waits for the GPU, the display or the system."""
_CHANGE = 0x7FFFFFFE
"""Not a function: the watched memory changed, and its new content follows."""
FIRST_MARK = 0x40000000
"""Not a function: the game came by a place with a mark. Those from here on are marks."""
_LEFT = 1 << 31
_TICK_RANGE = 1 << 32
_EVENT = struct.Struct("<II")


@dataclass(frozen=True, slots=True)
class HookCost:
    """How many ticks a hook adds to a call, between its two events and around them."""

    inside: int
    outside: int


@dataclass(slots=True)
class Call:
    """A call of a function in a frame, in ticks without those of the hooks."""

    function: int
    start: int
    end: int = 0
    goes_on: bool = False
    """Whether it began in an earlier frame."""
    calls: list[Call] = field(default_factory=list)
    mark: int | None = None
    """The last that it came by."""

    @property
    def total(self) -> int:
        return self.end - self.start

    @property
    def own(self) -> int:
        return max(self.total - sum(call.total for call in self.calls), 0)


@dataclass(frozen=True, slots=True)
class Change:
    """The watched memory was found changed as the game entered or left a function, so the
    code that ran since it did so before changed it."""

    within: Call
    """The call that the code is of."""
    callers: tuple[int, ...]
    """The functions it was called from, the main loop first."""
    calls_before: int
    mark: int | None
    """The last mark that the call had come by."""
    content: bytes

    @property
    def after(self) -> int | None:
        """The function that the call had called last."""
        return self.within.calls[self.calls_before - 1].function if self.calls_before else None

    @property
    def before(self) -> int | None:
        """The function that the call called next."""
        following = self.within.calls[self.calls_before :]
        return following[0].function if following else None


@dataclass(frozen=True, slots=True)
class Frame:
    """What the game did from one call of its main loop to the next."""

    number: int
    whole: Call
    unfinished: tuple[int, ...] = ()
    """The functions the game was in when the trace ended, for the last frame."""
    changes: tuple[Change, ...] = ()
    """Of the watched memory, in the order they were made."""

    @property
    def total(self) -> int:
        return self.whole.total

    @property
    def work(self) -> int:
        """Its time less what the game waited."""
        return self.total - sum(
            call.total
            for call, callers in walk(self.whole)
            if call.function == WAIT and WAIT not in callers
        )


@dataclass(slots=True)
class Times:
    """What a function took over some frames."""

    function: int
    calls: int = 0
    total: int = 0
    """With the functions it called; a function that calls itself counts once."""
    own: int = 0


def read(events: bytes, first_frame: int, cost: HookCost, watched: int = 0) -> list[Frame]:
    """The frames in a trace, the last also when it did not end. watched is the size of the
    memory that the trace tells the changes of."""
    frames: list[Frame] = []
    open_calls: list[Call] = []
    changes: list[Change] = []
    spent = now = 0
    before: int | None = None
    trace = _EVENT.iter_unpack(events)
    for tick, what in trace:
        if what == _CHANGE:
            changes.append(_change(open_calls, _content(trace, watched)))
            continue
        if FIRST_MARK <= what < _CHANGE:
            open_calls[-1].mark = what
            continue
        spent += 0 if before is None else (tick - before) % _TICK_RANGE
        before = tick
        now = max(spent, now)
        function = what & ~_LEFT
        if function == MAIN_LOOP:
            if what & _LEFT:
                open_calls = _go_on(open_calls, now)
            else:
                _end(open_calls, now)
                number = first_frame + len(frames)
                frames.append(Frame(number, open_calls[0], changes=tuple(changes)))
                changes = []
        elif what & _LEFT:
            if any(call.function == function for call in open_calls[1:]):
                while _leave(open_calls, now) != function:
                    pass
            spent -= cost.outside if function != WAIT else 0
        else:
            call = Call(function, now)
            open_calls[-1].calls.append(call)
            open_calls.append(call)
            spent -= cost.inside if function != WAIT else 0
    if open_calls and open_calls[0].end == 0:
        unfinished = tuple(call.function for call in open_calls[1:])
        _end(open_calls, now)
        number = first_frame + len(frames)
        frames.append(Frame(number, open_calls[0], unfinished, tuple(changes)))
    return frames


def _content(trace: Iterator[tuple[int, int]], size: int) -> bytes:
    events = -(-size // _EVENT.size)
    return b"".join(_EVENT.pack(*event) for event in itertools.islice(trace, events))[:size]


def _change(open_calls: Sequence[Call], content: bytes) -> Change:
    *callers, within = open_calls
    return Change(
        within=within,
        callers=tuple(call.function for call in callers),
        calls_before=len(within.calls),
        mark=within.mark,
        content=content,
    )


def _go_on(open_calls: Sequence[Call], now: int) -> list[Call]:
    """The calls that a new frame starts in: those the last one ended in."""
    again = [Call(MAIN_LOOP, now)]
    for call in open_calls[1:]:
        following = Call(call.function, now, goes_on=True)
        again[-1].calls.append(following)
        again.append(following)
    return again


def _end(open_calls: Iterable[Call], now: int) -> None:
    for call in open_calls:
        call.end = now


def _leave(open_calls: list[Call], now: int) -> int:
    call = open_calls.pop()
    call.end = now
    return call.function


def by_function(frames: Iterable[Frame]) -> list[Times]:
    """The functions called in the frames, with the most time of their own first."""
    times: dict[int, Times] = {}
    for frame in frames:
        for call, callers in walk(frame.whole):
            if call is frame.whole:
                continue
            each = times.setdefault(call.function, Times(call.function))
            each.calls += not call.goes_on
            each.own += call.own
            if call.function not in callers:
                each.total += call.total
    return sorted(times.values(), key=lambda each: (-each.own, each.function))


def walk(whole: Call, callers: tuple[int, ...] = ()) -> Iterator[tuple[Call, tuple[int, ...]]]:
    """Each call, before those it made, with the functions it was called from."""
    waiting = [(whole, callers)]
    while waiting:
        call, above = waiting.pop()
        yield call, above
        below = (*above, call.function)
        waiting.extend((inner, below) for inner in reversed(call.calls))
