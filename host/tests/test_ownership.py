"""What of a build is the game's, and what the process has open at the console."""

from pathlib import Path

import pytest

from rc3ds import ownership
from rc3ds.dwarf import Dwarf
from rc3ds.image import Image

GAME = Path(__file__).parent / "data" / "process" / "game.elf"
CHANNELS, CHANNEL_SIZE, COUNT_OFFSET, COUNT_SIZE = 24, 12, 4, 2


@pytest.fixture(scope="module")
def image() -> Image:
    return Image.read(GAME)


@pytest.fixture(scope="module")
def stays(image: Image) -> list[ownership.Stretch]:
    return ownership.of_the_process(image, Dwarf.read(GAME))


def where(image: Image, name: str) -> ownership.Stretch:
    item = next(item for item in image.items if item.key.name == name)
    return ownership.Stretch(item.address, item.size)


@pytest.mark.parametrize("name", ["session", "volume", "serving", "fake_heap_end"])
def test_what_the_process_has_open_stays(
    image: Image, stays: list[ownership.Stretch], name: str
) -> None:
    assert where(image, name) in stays


@pytest.mark.parametrize(
    "name", ["score", "lives", "console_lines", "sound_queued", "traced_calls", "ndspChn"]
)
def test_what_describes_the_game_goes_back_with_it(
    image: Image, stays: list[ownership.Stretch], name: str
) -> None:
    assert where(image, name) not in stays


def test_the_dsp_goes_on_counting_the_queues_of_the_sound(
    image: Image, stays: list[ownership.Stretch]
) -> None:
    channels = where(image, "ndspChn")
    counts = [
        ownership.Stretch(channels.address + index * CHANNEL_SIZE + COUNT_OFFSET, COUNT_SIZE)
        for index in range(CHANNELS)
    ]

    assert [each for each in stays if each.size == COUNT_SIZE] == counts


def test_what_stays_is_told_in_the_order_of_the_addresses(
    stays: list[ownership.Stretch],
) -> None:
    assert stays == sorted(stays)


def test_the_code_of_the_probe_is_told_from_all_other(image: Image) -> None:
    is_the_probes = ownership.is_the_probes(Dwarf.read(GAME))
    serve = where(image, "serve")

    assert is_the_probes(serve.address)
    assert is_the_probes(serve.address + serve.size - 4)
    assert not is_the_probes(where(image, "main").address)
    assert not is_the_probes(where(image, "touch_channels").address)
    assert not is_the_probes(where(image, "score").address)
    assert not is_the_probes(0)
