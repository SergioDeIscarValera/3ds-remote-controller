import json
import struct
from pathlib import Path

from rc3ds.calls import (
    FIRST_MARK,
    MAIN_LOOP,
    TICKS_PER_SECOND,
    WAIT,
    Call,
    Frame,
    HookCost,
    Times,
    by_function,
    read,
)
from rc3ds.profile_report import describe, save_trace
from rc3ds.profiler import Name, Profile

UPDATE, DRAW, FREE = 1, 2, 3
LEFT = 1 << 31
CHANGE = 0x7FFFFFFE
FRAME_STARTS, FRAME_ENDS = LEFT, 0
NO_COST = HookCost(0, 0)
MS = TICKS_PER_SECOND // 1000


def trace(*events: tuple[int, int]) -> bytes:
    return b"".join(struct.pack("<II", tick & 0xFFFFFFFF, what) for tick, what in events)


def test_a_frame_holds_what_was_called_in_it() -> None:
    events = trace(
        (100, FRAME_STARTS),
        (110, UPDATE),
        (120, DRAW),
        (150, DRAW | LEFT),
        (170, UPDATE | LEFT),
        (200, FRAME_ENDS),
    )

    (frame,) = read(events, 7, NO_COST)

    assert (frame.number, frame.total, frame.whole.own) == (7, 100, 40)
    (update,) = frame.whole.calls
    assert (update.function, update.total, update.own) == (UPDATE, 60, 30)
    assert [(call.function, call.total) for call in update.calls] == [(DRAW, 30)]


def test_frames_follow_one_another_without_the_time_between() -> None:
    events = trace((0, FRAME_STARTS), (10, FRAME_ENDS), (1000, FRAME_STARTS), (1030, FRAME_ENDS))

    assert [(each.number, each.total) for each in read(events, 3, NO_COST)] == [(3, 10), (4, 30)]


def test_the_clock_may_wrap_around() -> None:
    events = trace((0xFFFFFFF0, FRAME_STARTS), (0x1_0000_0010, FRAME_ENDS))

    assert read(events, 0, NO_COST)[0].total == 0x20


def test_a_change_is_told_by_the_calls_around_it() -> None:
    events = trace(
        (100, FRAME_STARTS),
        (110, UPDATE),
        (120, DRAW),
        (130, DRAW | LEFT),
        (140, CHANGE),
        (0x04030201, 0x00000005),
        (140, FREE),
        (150, FREE | LEFT),
        (160, CHANGE),
        (0x0A090807, 0x0000000B),
        (160, UPDATE | LEFT),
        (170, FRAME_ENDS),
    )

    (frame,) = read(events, 0, NO_COST, watched=5)

    first, last = frame.changes
    assert (first.within.function, first.callers) == (UPDATE, (MAIN_LOOP,))
    assert (first.after, first.before, first.content) == (DRAW, FREE, bytes((1, 2, 3, 4, 5)))
    assert (last.after, last.before, last.content) == (FREE, None, bytes((7, 8, 9, 10, 11)))
    assert frame.total == 70


def test_a_change_is_told_by_the_last_mark_of_its_own_call() -> None:
    events = trace(
        (100, FRAME_STARTS),
        (110, UPDATE),
        (111, FIRST_MARK + 4),
        (112, FIRST_MARK + 7),
        (120, DRAW),
        (121, FIRST_MARK + 9),
        (130, DRAW | LEFT),
        (140, CHANGE),
        (0x04030201, 0),
        (140, UPDATE | LEFT),
        (170, FRAME_ENDS),
    )

    (frame,) = read(events, 0, NO_COST, watched=4)

    (change,) = frame.changes
    assert (change.within.function, change.mark) == (UPDATE, FIRST_MARK + 7)
    assert (frame.total, frame.whole.calls[0].own) == (70, 20)


def test_what_the_hooks_took_is_left_out() -> None:
    events = trace(
        (100, FRAME_STARTS),
        (110, UPDATE),
        (115, DRAW),
        (135, DRAW | LEFT),
        (150, UPDATE | LEFT),
        (170, FRAME_ENDS),
    )

    (frame,) = read(events, 0, HookCost(inside=5, outside=3))

    update = frame.whole.calls[0]
    draw = update.calls[0]
    assert (draw.total, update.own, frame.whole.own) == (15, 12, 27)


def test_what_the_game_waited_is_no_work() -> None:
    events = trace(
        (0, FRAME_STARTS),
        (10, DRAW),
        (20, WAIT),
        (25, WAIT),
        (60, WAIT | LEFT),
        (70, WAIT | LEFT),
        (90, DRAW | LEFT),
        (100, FRAME_ENDS),
    )

    (frame,) = read(events, 0, HookCost(inside=4, outside=1))

    assert (frame.total, frame.work) == (95, 45)
    assert Times(WAIT, calls=2, total=50, own=50) in by_function([frame])


def test_a_call_that_took_less_than_its_hook_takes_nothing() -> None:
    events = trace(
        (0, FRAME_STARTS), (10, UPDATE), (12, UPDATE | LEFT), (20, UPDATE), (22, UPDATE | LEFT),
        (40, FRAME_ENDS),
    )  # fmt: skip

    (frame,) = read(events, 0, HookCost(inside=6, outside=1))

    assert [call.total for call in frame.whole.calls] == [0, 0]
    assert frame.total == 40 - 2 * 7


def test_a_function_that_never_returns_ends_with_the_one_it_was_called_from() -> None:
    events = trace(
        (0, FRAME_STARTS), (10, UPDATE), (20, DRAW), (30, UPDATE | LEFT), (40, FRAME_ENDS)
    )

    (frame,) = read(events, 0, NO_COST)

    assert frame.whole.calls[0].calls[0].total == 10
    assert not frame.unfinished


def test_a_return_that_no_call_was_seen_for_is_passed_over() -> None:
    events = trace((0, FRAME_STARTS), (10, DRAW | LEFT), (40, FRAME_ENDS))

    assert read(events, 0, NO_COST)[0].whole.calls == []


def test_a_function_that_holds_the_main_loop_goes_on_in_the_next_frame() -> None:
    events = trace(
        (0, FRAME_STARTS), (10, UPDATE), (30, FRAME_ENDS),
        (50, FRAME_STARTS), (90, UPDATE | LEFT), (95, FRAME_ENDS),
    )  # fmt: skip

    first, second = read(events, 0, NO_COST)

    assert first.whole.calls[0].total == 20
    assert second.whole.calls[0].total == 40
    assert by_function([first, second]) == [Times(UPDATE, calls=1, total=60, own=60)]


def test_a_trace_cut_short_tells_what_the_game_was_in() -> None:
    events = trace((0, FRAME_STARTS), (10, UPDATE), (20, DRAW))

    (frame,) = read(events, 5, NO_COST)

    assert frame.unfinished == (UPDATE, DRAW)
    assert frame.total == 20


def test_a_function_that_calls_itself_counts_its_time_once() -> None:
    inner = Call(UPDATE, 20, 40)
    outer = Call(UPDATE, 10, 60, calls=[inner])
    frame = Frame(0, Call(0, 0, 100, calls=[outer]))

    assert by_function([frame]) == [Times(UPDATE, calls=2, total=50, own=50)]


def profile(*frames: Frame, **others: object) -> Profile:
    known: dict[str, object] = {
        "keys": (),
        "build": None,
        "loop": None,
        "marks": (),
        "vague": frozenset(),
        "left_out": (),
        "lost": 0,
        "crashed": False,
        "came_from": None,
    }
    names = (
        Name("main loop"),
        Name("update", "game.c:12"),
        Name("draw", "game.c:40"),
        Name("free"),
    )
    return Profile(frames, names, **known | others)  # type: ignore[arg-type]


def busy_frame(number: int, length: int) -> Frame:
    """Of so many milliseconds, of which the last is a wait."""
    draws = [Call(DRAW, start * MS, (start + 1) * MS) for start in (2, 4)]
    update = Call(UPDATE, MS, 8 * MS, calls=draws)
    free = Call(FREE, 9 * MS, 9 * MS + 10)
    wait = Call(WAIT, (length - 1) * MS, length * MS)
    return Frame(number, Call(0, 0, length * MS, calls=[update, free, wait]))


def test_the_report_puts_the_time_of_each_function_and_who_called_it() -> None:
    text = describe(profile(busy_frame(30, 10), busy_frame(31, 12)))

    assert text.startswith(
        "frames 30 to 31: 10.000 ms of work and 1.000 ms of waiting each; "
        "the most work, 11.000 ms, in frame 31"
    )
    table = text.split("\n\n")[1].splitlines()
    assert table[1].split() == ["5.000", "7.000", "1", "update", "game.c:12"]
    assert table[2].split() == ["2.000", "2.000", "2", "draw", "game.c:40"]
    assert table[3].split()[:4] == ["1.000", "1.000", "1", "waiting"]
    assert table[-1].split() == ["3.000", "outside", "them"]
    tree = text.split("\n\n")[2].splitlines()
    assert tree == [
        "frame 31, by who called whom:",
        "    7.000  update",
        "    2.000    draw x2",
        "    1.000  waiting",
    ]


def test_the_report_keeps_to_the_rows_asked_for() -> None:
    table = describe(profile(busy_frame(1, 10)), rows=1).split("\n\n")[1].splitlines()

    assert table[2].split() == ["3.000", "3", "more", "functions"]


def test_the_report_tells_what_to_know_about_it() -> None:
    crashed = Frame(8, Call(0, 0, MS), unfinished=(UPDATE, DRAW))
    text = describe(profile(crashed, crashed=True, lost=12, left_out=("odd",), came_from=90))

    assert "crashed in frame 8, in update > draw" in text
    assert "12 events are missing" in text
    assert "cannot be hooked: odd" in text
    assert "back at frame 90" in text
    assert describe(profile()) == "the game ran no frame"


def test_the_trace_opens_in_a_viewer(tmp_path: Path) -> None:
    file = tmp_path / "trace.json"

    save_trace(profile(busy_frame(30, 10)), file)

    events = json.loads(file.read_text(encoding="utf-8"))["traceEvents"]
    names = [each["name"] for each in events]
    assert names == ["frame 30", "update", "draw", "draw", "free", "waiting"]
    assert events[2]["ph"] == "X"
    assert round(events[2]["ts"]) == 2000
    assert round(events[2]["dur"]) == 1000
