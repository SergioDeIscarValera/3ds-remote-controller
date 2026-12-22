"""How it is told who changed a variable."""

from rc3ds.blame import Blame, CallMade, Write, describe
from rc3ds.profiler import Name

BOUNCE = Name("bounce", "world.c:57")
CLAMP, PLAY = CallMade("clamp", 61), CallMade("play", None)


def write(value: str, after: CallMade | None = None, before: CallMade | None = None) -> Write:
    return Write(value, BOUNCE, ("update", "main loop"), after, before)


def blamed(*writes: Write) -> Blame:
    return Blame("bounces", 412, "3", "4", writes, came_from=500)


def test_one_change_is_told_with_the_calls_around_it() -> None:
    assert describe(blamed(write("4", after=CLAMP, before=PLAY))).splitlines() == [
        "frame 412 changes bounces from 3 to 4",
        "  in bounce, world.c:57, after it called clamp in line 61, before it called play",
        "    called by update < main loop",
        "the game is back at frame 500",
    ]


def test_each_of_several_changes_tells_its_value() -> None:
    lines = describe(blamed(write("0"), write("4", before=PLAY))).splitlines()

    assert lines[1] == "  to 0 in bounce, world.c:57"
    assert lines[3] == "  to 4 in bounce, world.c:57, before it called play"


def test_of_many_changes_the_last_are_shown() -> None:
    lines = describe(blamed(*(write(str(value)) for value in range(20)))).splitlines()

    assert lines[1] == "  12 earlier changes in that frame, then"
    assert lines[2].startswith("  to 12 in")


def test_a_change_from_outside_is_told_as_such() -> None:
    assert "another thread" in describe(blamed())
