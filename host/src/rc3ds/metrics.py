"""Summaries of the frames a game that links the probe has timed, and of its memory."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from rc3ds.protocol.messages import FrameSample, MemoryStatusResponse

REFRESH_US = 16_713
"""One refresh of the 3DS screens, as measured: 59.83 Hz."""
LATE_US = REFRESH_US * 21 // 20
"""A frame longer than this missed its refresh; the 5 % spares the timer's jitter."""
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
    longest: tuple[tuple[int, FrameSample], ...]
    """The longest frames with their numbers, longest first."""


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


def summarize(first: int, frames: Sequence[FrameSample]) -> Summary:
    """Frames numbered from first; ValueError when there are none."""
    numbered = list(enumerate(frames, start=first))
    longest = sorted(numbered, key=lambda entry: (-entry[1].frame_us, entry[0]))[:LONGEST]
    return Summary(
        first=first,
        count=len(frames),
        seconds=sum(frame.frame_us for frame in frames) / _US_PER_SECOND,
        frame=spread([frame.frame_us for frame in frames]),
        cpu=spread([frame.cpu_us for frame in frames]),
        gpu=spread([frame.gpu_us for frame in frames]),
        late=sum(frame.frame_us > LATE_US for frame in frames),
        longest=tuple(longest),
    )


def describe(summary: Summary) -> str:
    frames = "1 frame" if summary.count == 1 else f"{summary.count} frames"
    lines = [
        f"{frames} over {summary.seconds:.2f} s, {summary.late} late "
        f"(longer than {_ms(LATE_US)} ms, a missed refresh)",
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
