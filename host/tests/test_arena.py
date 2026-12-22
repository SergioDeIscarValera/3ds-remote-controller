"""Where in the game's memory each reload goes."""

from rc3ds.arena import Arena
from rc3ds.relink import Placed

STARTED_LAST_AT_0X800 = Arena(address=0x1000, size=0x1000, used=0xF00, live=0x800)


def test_an_arena_is_written_again_up_to_the_code_that_runs() -> None:
    again = STARTED_LAST_AT_0X800.from_its_start(0x800, homes=[])

    assert again == Arena(address=0x1000, size=0x1000)
    assert STARTED_LAST_AT_0X800.from_its_start(0x801, homes=[]) is None


def test_an_arena_is_not_written_over_a_variable_that_the_game_has() -> None:
    below, inside = Placed(0xFFC, 4), Placed(0x17FC, 4)

    assert STARTED_LAST_AT_0X800.from_its_start(0x7FC, homes=[below, inside]) is not None
    assert STARTED_LAST_AT_0X800.from_its_start(0x800, homes=[below, inside]) is None
