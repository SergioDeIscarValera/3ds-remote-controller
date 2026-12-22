"""How it is told who changed a variable."""

import os
from pathlib import Path

from rc3ds.blame import Blame, Write, describe
from rc3ds.profiler import Name
from rc3ds.symbols import Place
from rc3ds.variables import Difference

BOUNCE = Place("bounce", "/game/world.c", 42)
STEP = Place("step", "/game/world.c", 65)
WHOLE = Difference("", "3", "4")


def write(
    *changes: Difference,
    lines: tuple[Place, ...] = (BOUNCE, STEP),
    after: str | None = None,
    before: str | None = None,
    by_calling: str | None = None,
    worked_out_in: tuple[Place, ...] = (),
) -> Write:
    return Write(
        changes=changes or (WHOLE,),
        function=Name("step", "world.c:60"),
        callers=("update", "main loop"),
        after=after,
        before=before,
        lines=lines,
        by_calling=by_calling,
        worked_out_in=worked_out_in,
    )


def told(*writes: Write, whole: Difference = WHOLE, build: Path | None = None) -> list[str]:
    return describe(Blame("bounces", 412, (whole,), writes, 500, build)).splitlines()


def test_one_write_is_told_by_its_line_and_those_that_led_to_it() -> None:
    assert told(write()) == [
        "frame 412 changes bounces from 3 to 4",
        "  in bounce, world.c:42",
        "    called by step, world.c:65 < update < main loop",
        "the game is back at frame 500",
    ]


def test_without_a_line_the_calls_around_it_tell_where() -> None:
    assert told(write(lines=(), after="clamp", before="play"))[1:3] == [
        "  in step, world.c:60, after it called clamp, before it called play",
        "    called by update < main loop",
    ]


def test_what_a_library_wrote_is_told_by_the_call() -> None:
    assert told(write(by_calling="memcpy"))[1] == "  in bounce, world.c:42, by calling memcpy"


def test_a_value_written_later_is_told_where_it_was_worked_out() -> None:
    lines = told(write(worked_out_in=(Place("clamp", "/game/world.c", 12),)))

    assert lines[2] == "    with the value from clamp, world.c:12"


def test_several_writes_tell_what_each_changed_and_who_called_them_once() -> None:
    lines = told(
        write(Difference("", "3", "0")),
        write(Difference("", "0", "4")),
    )

    assert lines[1:] == [
        "  from 3 to 0 in bounce, world.c:42",
        "  from 0 to 4 in bounce, world.c:42",
        "    called by step, world.c:65 < update < main loop",
        "the game is back at frame 500",
    ]


def test_of_a_struct_only_the_members_that_changed_are_told() -> None:
    members = [Difference(f"[{index}]", "0", "1") for index in range(5)]

    lines = told(write(*members), whole=members[0])

    assert lines[0] == "frame 412 changes bounces"
    assert lines[1] == (
        "  [0] from 0 to 1, [1] from 0 to 1, [2] from 0 to 1, and 2 more in bounce, world.c:42"
    )


def test_of_many_writes_the_last_are_shown() -> None:
    lines = told(*(write(Difference("", str(value), str(value + 1))) for value in range(20)))

    assert lines[1] == "  12 earlier writes, then"
    assert lines[2].startswith("  from 12 to 13 in")


def test_a_change_from_outside_is_told_as_such() -> None:
    assert "another thread" in told()[1]


def test_the_source_is_shown_unless_it_changed_after_the_build(tmp_path: Path) -> None:
    source, build = tmp_path / "world.c", tmp_path / "game.elf"
    source.write_text("one\n    two;\n")
    build.write_bytes(b"")
    here = (Place("bounce", str(source), 2),)

    os.utime(build, (1000, 2000))
    os.utime(source, (1000, 1999))
    assert told(write(lines=here), build=build)[2] == "      two;"

    os.utime(source, (1000, 2001))
    assert "two;" not in "\n".join(told(write(lines=here), build=build))
