import pytest

from rc3ds.metrics import (
    LATE_US,
    REFRESH_US,
    Budget,
    BudgetSyntaxError,
    Spread,
    Summary,
    describe,
    describe_budgets,
    describe_memory,
    measure,
    parse_budget,
    spread,
    summarize,
)
from rc3ds.protocol.messages import FrameSample, MemoryStatusResponse


def summary_of(first: int, frames: list[FrameSample]) -> Summary:
    summary = summarize(first, frames)
    assert summary is not None
    return summary


def test_percentiles_take_the_nearest_rank() -> None:
    assert spread(list(range(1, 101))) == Spread(p50=50, p95=95, p99=99, max=100)
    assert spread([7]) == Spread(7, 7, 7, 7)
    assert spread([30, 10, 20]) == Spread(20, 30, 30, 30)


def test_nothing_has_no_spread() -> None:
    with pytest.raises(ValueError, match="no values"):
        spread([])


def test_a_frame_is_late_only_past_the_refresh_and_its_margin() -> None:
    frames = [
        FrameSample(REFRESH_US, 100, 0, 0),
        FrameSample(LATE_US, 100, 0, 0),
        FrameSample(LATE_US + 1, 9, 0, 0),
    ]

    summary = summary_of(40, frames)

    assert summary.late == 1
    assert summary.first == 40
    assert summary.count == 3
    assert summary.seconds == pytest.approx((REFRESH_US + 2 * LATE_US + 1) / 1_000_000)


def test_the_longest_frames_come_first_and_ties_keep_their_order() -> None:
    frames = [FrameSample(length, 0, 0, 0) for length in (10, 30, 20, 30, 5, 1, 2)]

    summary = summary_of(100, frames)

    assert [number for number, _ in summary.longest] == [101, 103, 102, 100, 104]


def test_the_description_names_counts_percentiles_and_the_longest_frames() -> None:
    frames = [FrameSample(16_713, 230, 0, 0), FrameSample(23_080, 6_550, 13_580, 0)]

    lines = describe(summary_of(7, frames)).splitlines()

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
    assert describe(summary_of(0, [FrameSample(1000, 10, 0, 0)])).startswith("1 frame over")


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


MEMORY = MemoryStatusResponse(
    heap_used=577_384, heap_size=24 << 20, linear_free=31 << 20, linear_size=32 << 20, vram_free=0
)
SUMMARY = summary_of(
    0,
    [
        FrameSample(16_713, 300, 7_000, 0),
        FrameSample(23_000, 6_500, 13_600, 0),
        FrameSample(16_700, 200, 0, 0),
    ],
)


@pytest.mark.parametrize(
    ("text", "budget"),
    [
        ("frame.p95<=16.8ms", Budget("frame.p95<=16.8ms", "frame.p95", "<=", 16_800)),
        (" cpu.max < 5 ms ", Budget("cpu.max < 5 ms", "cpu.max", "<", 5_000)),
        ("gpu.p50>=1s", Budget("gpu.p50>=1s", "gpu.p50", ">=", 1_000_000)),
        ("frame.p99>250us", Budget("frame.p99>250us", "frame.p99", ">", 250)),
        ("late==0", Budget("late==0", "late", "==", 0)),
        ("heap_used<20MiB", Budget("heap_used<20MiB", "heap_used", "<", 20 << 20)),
        ("Linear_Free>=512KiB", Budget("Linear_Free>=512KiB", "linear_free", ">=", 512 << 10)),
        ("vram_free>0", Budget("vram_free>0", "vram_free", ">", 0)),
    ],
)
def test_a_budget_is_kept_in_microseconds_frames_or_bytes(text: str, budget: Budget) -> None:
    assert parse_budget(text) == budget


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("frame.p95", "expected NAME OP VALUE"),
        ("frame.p95<=fast", "expected NAME OP VALUE"),
        ("fps>=60", "'fps' is not one of"),
        ("frame.p90<=16ms", "'frame.p90' is not one of"),
        ("frame.p95<=16.8", "frame.p95 takes 'us', 'ms', 's'"),
        ("heap_used<5ms", "heap_used takes 'b', 'kib', 'mib'"),
        ("late<3ms", "late counts frames and takes no unit"),
    ],
)
def test_a_budget_that_cannot_be_read_says_why(text: str, complaint: str) -> None:
    with pytest.raises(BudgetSyntaxError, match=complaint):
        parse_budget(text)


@pytest.mark.parametrize(
    ("text", "holds"),
    [
        ("frame.max<=23ms", True),
        ("frame.max<23ms", False),
        ("cpu.p50>=0.3ms", True),
        ("cpu.p50>0.3ms", False),
        ("gpu.max==13.6ms", True),
        ("late==1", True),
        ("late==0", False),
        ("heap_used<563KiB", False),
        ("heap_used<=577384b", True),
        ("vram_free>0", False),
    ],
)
def test_a_budget_compares_the_measure_with_its_limit(text: str, holds: bool) -> None:
    budget = parse_budget(text)

    assert budget.holds(measure(budget.name, SUMMARY, MEMORY)) is holds


def test_each_budget_is_reported_with_what_was_measured() -> None:
    budgets = [parse_budget(text) for text in ("frame.p95<=16.8ms", "late==1", "heap_used<1MiB")]

    report, failed = describe_budgets(budgets, SUMMARY, MEMORY)

    assert failed == 1
    assert report.splitlines() == [
        "FAIL  frame.p95<=16.8ms: 23.000 ms",
        "ok    late==1: 1 frame",
        "ok    heap_used<1MiB: 564 KiB (577384 B)",
    ]


def test_a_time_just_over_its_budget_does_not_read_as_equal() -> None:
    summary = summary_of(0, [FrameSample(16_801, 0, 0, 0)])

    report, failed = describe_budgets([parse_budget("frame.max<=16.8ms")], summary, MEMORY)

    assert (report, failed) == ("FAIL  frame.max<=16.8ms: 16.801 ms", 1)


def test_frames_held_for_stepping_are_left_out_and_counted() -> None:
    frames = [
        FrameSample(16_700, 300, 0, 0),
        FrameSample(900_000, 200, 0, 1),
        FrameSample(16_720, 400, 0, 0),
    ]

    summary = summary_of(10, frames)

    assert summary.count == 2
    assert summary.held == 1
    assert summary.late == 0
    assert summary.frame.max == 16_720
    assert [number for number, _ in summary.longest] == [12, 10]
    assert describe(summary).splitlines()[0].endswith("; 1 held for stepping left out")


def test_only_held_frames_leave_nothing_to_summarise() -> None:
    assert summarize(0, [FrameSample(900_000, 0, 0, 1)]) is None
    assert summarize(0, []) is None
