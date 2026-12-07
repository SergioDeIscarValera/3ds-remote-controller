import pytest

from rc3ds.metrics import (
    LATE_US,
    REFRESH_US,
    Spread,
    describe,
    describe_memory,
    spread,
    summarize,
)
from rc3ds.protocol.messages import FrameSample, MemoryStatusResponse


def test_percentiles_take_the_nearest_rank() -> None:
    assert spread(list(range(1, 101))) == Spread(p50=50, p95=95, p99=99, max=100)
    assert spread([7]) == Spread(7, 7, 7, 7)
    assert spread([30, 10, 20]) == Spread(20, 30, 30, 30)


def test_nothing_has_no_spread() -> None:
    with pytest.raises(ValueError, match="no values"):
        spread([])


def test_a_frame_is_late_only_past_the_refresh_and_its_margin() -> None:
    frames = [
        FrameSample(REFRESH_US, 100, 0),
        FrameSample(LATE_US, 100, 0),
        FrameSample(LATE_US + 1, 9, 0),
    ]

    summary = summarize(40, frames)

    assert summary.late == 1
    assert summary.first == 40
    assert summary.count == 3
    assert summary.seconds == pytest.approx((REFRESH_US + 2 * LATE_US + 1) / 1_000_000)


def test_the_longest_frames_come_first_and_ties_keep_their_order() -> None:
    frames = [FrameSample(length, 0, 0) for length in (10, 30, 20, 30, 5, 1, 2)]

    summary = summarize(100, frames)

    assert [number for number, _ in summary.longest] == [101, 103, 102, 100, 104]


def test_the_description_names_counts_percentiles_and_the_longest_frames() -> None:
    frames = [FrameSample(16_713, 230, 0), FrameSample(23_080, 6_550, 13_580)]

    lines = describe(summarize(7, frames)).splitlines()

    assert lines == [
        "2 frames over 0.04 s, 1 late (longer than 17.55 ms, a missed refresh)",
        "",
        "           p50      p95      p99      max  ms",
        "frame    16.71    23.08    23.08    23.08",
        "cpu       0.23     6.55     6.55     6.55",
        "gpu       0.00    13.58    13.58    13.58",
        "",
        "longest frames:",
        "  #8  23.08 ms, cpu 6.55 ms, gpu 13.58 ms",
        "  #7  16.71 ms, cpu 0.23 ms, gpu 0.00 ms",
    ]


def test_one_frame_is_said_in_the_singular() -> None:
    assert describe(summarize(0, [FrameSample(1000, 10, 0)])).startswith("1 frame over")


def test_memory_reads_in_kibibytes_and_mebibytes() -> None:
    memory = MemoryStatusResponse(
        heap_used=577_384,
        heap_size=24 << 20,
        linear_free=31_941_632,
        linear_size=32 << 20,
        vram_free=5_715_456,
    )

    assert describe_memory(memory).splitlines() == [
        "heap  564 KiB in use of 24.0 MiB",
        "linear  30.5 MiB free of 32.0 MiB",
        "VRAM  5.5 MiB free",
    ]


def test_no_free_vram_says_what_it_can_mean() -> None:
    memory = MemoryStatusResponse(0, 1 << 20, 0, 1 << 20, 0)

    assert describe_memory(memory).splitlines()[-1] == (
        "VRAM  none allocated through libctru, or none free"
    )
