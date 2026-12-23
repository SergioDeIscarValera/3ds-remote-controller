"""What is remembered of a game whose instructions others stand in place of."""

from pathlib import Path

from rc3ds.leftovers import Leftovers


def test_what_is_noted_stays_until_it_is_forgotten(tmp_path: Path) -> None:
    place = tmp_path / "run.left"
    leftovers = Leftovers(place)
    assert leftovers.instructions == {}
    leftovers.forget()

    leftovers.note({0x100000: 0xE1A00000, 0x100004: 0xE12FFF1E})
    leftovers.note({0x100004: 0xE12FFF1E})
    leftovers.note({0x100008: 0xE3A00000})

    noted = {0x100000: 0xE1A00000, 0x100004: 0xE12FFF1E, 0x100008: 0xE3A00000}
    assert Leftovers(place).instructions == noted
    leftovers.forget()
    assert Leftovers(place).instructions == {}
    assert not list(tmp_path.iterdir())
