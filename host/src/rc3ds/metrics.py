"""Summaries of the frames a game that links the probe has timed, and of its memory."""

from __future__ import annotations

import math
import operator
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from rc3ds.protocol.messages import MemoryStatusResponse, PacedFrame

REFRESH_US = 16_713
"""One refresh of the 3DS screens, as measured: 59.83 Hz."""
LATE_US = REFRESH_US * 21 // 20
"""A frame that waits for no refresh missed one when it is longer; the 5 % spares the timer's
jitter."""
LONGEST = 5
_US_PER_MS = 1000
_US_PER_SECOND = 1_000_000
_KIB = 1024
_MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Spread:
    """Nearest-rank percentiles, in microseconds."""

    p50: int
    p95: int
    p99: int
    max: int


@dataclass(frozen=True, slots=True)
class Summary:
    first: int
    """The number of the first frame summarised."""
    count: int
    seconds: float
    frame: Spread
    cpu: Spread
    gpu: Spread
    late: int
    longest: tuple[tuple[int, PacedFrame], ...]
    """The longest frames with their numbers, longest first."""
    held: int = 0
    """Frames the game was held in for stepping, left out of everything above."""

    @property
    def fps(self) -> float:
        return self.count / self.seconds if self.seconds else 0.0


def spread(values: Sequence[int]) -> Spread:
    if not values:
        raise ValueError("no values to spread")
    ordered = sorted(values)
    return Spread(
        _percentile(ordered, 50), _percentile(ordered, 95), _percentile(ordered, 99), ordered[-1]
    )


def _percentile(ordered: Sequence[int], percent: int) -> int:
    rank = max(math.ceil(percent / 100 * len(ordered)), 1)
    return ordered[rank - 1]


def late_ones(frames: Sequence[PacedFrame]) -> list[bool]:
    """Which frames the screen was refreshed without, though the game had meant them for it.

    What a game works between its wait for the display and the end of the frame delays the next
    one's picture, so when that one comes late the longer of both is the one that was.
    """
    late = [frame.took > frame.due if frame.due else frame.frame_us > LATE_US for frame in frames]
    for index in range(1, len(frames)):
        before, frame = frames[index - 1], frames[index]
        if late[index] and not late[index - 1] and before.frame_us > frame.frame_us:
            late[index - 1], late[index] = True, False
    return late


def summarize(first: int, frames: Sequence[PacedFrame]) -> Summary | None:
    """Frames numbered from first, without those held for stepping; None when none is left."""
    numbered = [
        (number, frame) for number, frame in enumerate(frames, start=first) if not frame.held
    ]
    if not numbered:
        return None
    timed = [frame for _, frame in numbered]
    longest = sorted(numbered, key=lambda entry: (-entry[1].frame_us, entry[0]))[:LONGEST]
    return Summary(
        first=first,
        count=len(timed),
        seconds=sum(frame.frame_us for frame in timed) / _US_PER_SECOND,
        frame=spread([frame.frame_us for frame in timed]),
        cpu=spread([frame.cpu_us for frame in timed]),
        gpu=spread([frame.gpu_us for frame in timed]),
        late=sum(late_ones(timed)),
        longest=tuple(longest),
        held=len(frames) - len(timed),
    )


def describe(summary: Summary) -> str:
    frames = "1 frame" if summary.count == 1 else f"{summary.count} frames"
    held = f"; {summary.held} held for stepping left out" if summary.held else ""
    lines = [
        f"{frames} over {summary.seconds:.2f} s, {summary.fps:.1f} fps, "
        f"{summary.late} late (missed the refresh meant for them){held}",
        "",
        f"{'':5} {'p50':>8} {'p95':>8} {'p99':>8} {'max':>8}  ms",
        _row("frame", summary.frame),
        _row("cpu", summary.cpu),
        _row("gpu", summary.gpu),
        "",
        "longest frames:",
    ]
    lines.extend(
        f"  #{number}  {_ms(sample.frame_us)} ms, cpu {_ms(sample.cpu_us)} ms, "
        f"gpu {_ms(sample.gpu_us)} ms"
        for number, sample in summary.longest
    )
    return "\n".join(lines)


def describe_memory(memory: MemoryStatusResponse) -> str:
    vram = (
        "VRAM  none allocated through libctru, or none free"
        if memory.vram_free == 0
        else f"VRAM  {_size(memory.vram_free)} free"
    )
    return "\n".join(
        [
            f"heap  {_size(memory.heap_used)} in use of {_size(memory.heap_size)}",
            f"linear  {_size(memory.linear_free)} free of {_size(memory.linear_size)}",
            vram,
        ]
    )


def _size(size: int) -> str:
    if size >= _MIB:
        return f"{size / _MIB:.1f} MiB"
    return f"{size / _KIB:.0f} KiB"


def _row(name: str, values: Spread) -> str:
    cells = (values.p50, values.p95, values.p99, values.max)
    return f"{name:5} " + " ".join(f"{_ms(value):>8}" for value in cells)


def _ms(microseconds: int) -> str:
    return f"{microseconds / _US_PER_MS:.2f}"


class BudgetSyntaxError(ValueError):
    """A budget that cannot be read."""


_COMPARISONS: dict[str, Callable[[float, float], bool]] = {
    "<=": operator.le,
    ">=": operator.ge,
    "==": operator.eq,
    "<": operator.lt,
    ">": operator.gt,
}
_TIME_UNITS = {"us": 1, "ms": _US_PER_MS, "s": _US_PER_SECOND}
_SIZE_UNITS = {"": 1, "b": 1, "kib": _KIB, "mib": _MIB}
_SPREADS = ("frame", "cpu", "gpu")
_PERCENTILES = ("p50", "p95", "p99", "max")
_MEMORY = ("heap_used", "linear_free", "vram_free")
BUDGET_NAMES = (
    *(f"{name}.{point}" for name in _SPREADS for point in _PERCENTILES),
    "late",
    *_MEMORY,
)
_BUDGET = re.compile(r"\s*([a-z0-9_.]+)\s*(<=|>=|==|<|>)\s*([0-9]+(?:\.[0-9]+)?)\s*([a-z]*)\s*")


@dataclass(frozen=True, slots=True)
class Budget:
    """A limit on one measure, such as frame.p95 <= 16.8 ms, kept in its base unit."""

    text: str
    name: str
    comparison: str
    limit: float

    def holds(self, actual: float) -> bool:
        return _COMPARISONS[self.comparison](actual, self.limit)


def parse_budget(text: str) -> Budget:
    """NAME OP VALUE[UNIT]: times take us, ms or s, memory B, KiB or MiB, late a count."""
    match = _BUDGET.fullmatch(text.lower())
    if match is None:
        raise BudgetSyntaxError(f"{text!r}: expected NAME OP VALUE, such as frame.p95<=16.8ms")
    name, comparison, number, unit = match.groups()
    if name not in BUDGET_NAMES:
        raise BudgetSyntaxError(f"{text!r}: {name!r} is not one of {', '.join(BUDGET_NAMES)}")
    return Budget(text.strip(), name, comparison, float(number) * _scale(text, name, unit))


def _scale(text: str, name: str, unit: str) -> int:
    if name == "late":
        if unit:
            raise BudgetSyntaxError(f"{text!r}: late counts frames and takes no unit")
        return 1
    units = _SIZE_UNITS if name in _MEMORY else _TIME_UNITS
    if unit not in units:
        known = ", ".join(repr(known) for known in units if known)
        raise BudgetSyntaxError(f"{text!r}: {name} takes {known}")
    return units[unit]


def measure(name: str, summary: Summary, memory: MemoryStatusResponse) -> int:
    """The value a budget named name limits: microseconds, frames or bytes."""
    if name == "late":
        return summary.late
    if name in _MEMORY:
        value: int = getattr(memory, name)
        return value
    spread_name, point = name.split(".")
    measured: int = getattr(getattr(summary, spread_name), point)
    return measured


def check(budget: Budget, summary: Summary, memory: MemoryStatusResponse) -> tuple[bool, str]:
    """Whether the budget held, and what was measured, written for a person.

    Times show to the microsecond, so a value just over its limit does not read as equal.
    """
    actual = measure(budget.name, summary, memory)
    return budget.holds(actual), _shown(budget.name, actual)


def describe_budgets(
    budgets: Sequence[Budget], summary: Summary, memory: MemoryStatusResponse
) -> tuple[str, int]:
    """One line per budget with what was measured, and how many budgets failed."""
    lines = []
    failed = 0
    for budget in budgets:
        held, measured = check(budget, summary, memory)
        failed += not held
        lines.append(f"{'ok  ' if held else 'FAIL'}  {budget.text}: {measured}")
    return "\n".join(lines), failed


def _shown(name: str, value: int) -> str:
    if name == "late":
        return "1 frame" if value == 1 else f"{value} frames"
    if name in _MEMORY:
        return f"{_size(value)} ({value} B)"
    return f"{value / _US_PER_MS:.3f} ms"
