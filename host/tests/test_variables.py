import struct
from pathlib import Path
from typing import cast

import pytest

from rc3ds.connection import RemoteError
from rc3ds.dwarf import Array, Dwarf, DwarfError, Enumeration
from rc3ds.image import Image
from rc3ds.probe import Probe
from rc3ds.protocol.messages import ErrorCode
from rc3ds.variables import Difference, VariableError, Variables

DATA = Path(__file__).parent / "data"
GAME = DATA / "variables" / "game.elf"


_BO = (
    '{name = "Bo", position = {x = 0, y = 8}, mood = CALM, alive = false, lives = 3, level = 1, '
    "coins = 2, {whole = 5, part = {5, 0, 0, 0}}, next = NULL}"
)


class Memory:
    """The memory of a game that has just started, as a probe gives it."""

    def __init__(self, image: Image) -> None:
        self.segments = {
            segment.address: bytearray(_whole_pages(segment.data)) for segment in image.segments
        }
        self._writable = {segment.address for segment in image.segments if segment.writable}

    async def read_memory(self, address: int, size: int) -> bytes:
        start, data = self._holding(address, size)
        return bytes(data[address - start : address - start + size])

    async def write_memory(self, address: int, new: bytes) -> None:
        start, data = self._holding(address, len(new))
        if start not in self._writable:
            raise RemoteError(ErrorCode.INVALID_ARGUMENT, "not yours to write")
        data[address - start : address - start + len(new)] = new

    def _holding(self, address: int, size: int) -> tuple[int, bytearray]:
        for start, data in self.segments.items():
            if start <= address and address + size <= start + len(data):
                return start, data
        raise RemoteError(ErrorCode.INVALID_ARGUMENT, "no such memory")


def _whole_pages(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4096)


@pytest.fixture(scope="module")
def dwarf() -> Dwarf:
    return Dwarf.read(GAME)


@pytest.fixture
def game(dwarf: Dwarf) -> Variables:
    memory = Memory(Image.read(GAME))
    return Variables(cast(Probe, memory), dwarf, lambda address: address)


def test_names_are_those_of_the_source(game: Variables) -> None:
    assert game.names() == [
        "big",
        "initial",
        "leader",
        "limit",
        "tiles",
        "title",
        "update::count",
        "world::players",
        "world::time",
    ]


@pytest.fixture
def twice() -> Variables:
    """A game with some names in two files."""
    elf = DATA / "variables" / "twice.elf"
    memory = Memory(Image.read(elf))
    return Variables(cast(Probe, memory), Dwarf.read(elf), lambda address: address)


async def test_a_name_that_two_files_have_takes_its_file(twice: Variables) -> None:
    with pytest.raises(VariableError, match=r"write game\.cpp:tiles or other\.cpp:tiles"):
        await twice.show("tiles")
    with pytest.raises(VariableError, match=r"game\.cpp:update::count or other\.cpp:again::count"):
        await twice.set("count", "1")

    assert await twice.show("other.cpp:tiles") == "{7, 8}"
    assert await twice.show("again::count") == "3"
    assert await twice.show("update::count") == "10"


async def test_the_list_tells_the_file_of_a_name_that_two_have(twice: Variables) -> None:
    names = twice.names()

    assert {"game.cpp:tiles", "other.cpp:tiles", "title"} <= set(names)
    assert "tiles" not in names
    assert "other.cpp:tiles = {7, 8}" in [line async for line in twice.lines([])]


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("initial", "82 'R'"),
        ("limit", "99"),
        ("big", "1099511627776"),
        ("world::time", "1.5"),
        ("time", "1.5"),
        ("game.cpp:tiles", "{{1, 2, 3}, {4, 5, 6}}"),
        ("tiles[1]", "{4, 5, 6}"),
        ("tiles[1][2]", "6"),
        ("update::count", "10"),
        ("count", "10"),
        ("world::players[0].name", '"Ana"'),
        ("world::players[0].position", "{x = 1.25, y = -2}"),
        ("world::players[0].mood", "ANGRY"),
        ("world::players[0].alive", "true"),
        ("world::players[0].lives", "-1"),
        ("world::players[0].level", "7"),
        ("world::players[0].coins", "1000"),
        ("world::players[0].whole", str(0x04030201)),
        ("world::players[0].part[2]", "3"),
        ("leader->next->name", '"Bo"'),
        ("leader->next->next", "NULL"),
        ("*leader->next", _BO),
        ("leader[1].position.y", "8"),
        (" world::players [ 0x1 ] . lives", "3"),
    ],
)
async def test_shows_a_value_as_c_writes_it(game: Variables, expression: str, value: str) -> None:
    assert await game.show(expression) == value


async def test_shows_a_whole_structure_and_the_text_behind_a_pointer(game: Variables) -> None:
    whole = await game.show("world::players[1]")
    assert whole == _BO
    assert (await game.show("title")).endswith(' "Hot \\"reload\\""')


@pytest.mark.parametrize(
    ("expression", "value", "shown"),
    [
        ("world::time", "-0.25", "-0.25"),
        ("world::players[0].position.x", "3", "3"),
        ("world::players[0].mood", "CALM", "CALM"),
        ("world::players[0].mood", "3", "ANGRY"),
        ("world::players[0].alive", "false", "false"),
        ("world::players[0].lives", "-128", "-128"),
        ("world::players[0].name", "Eva", '"Eva"'),
        ("leader", "NULL", "NULL"),
        ("initial", "'z'", "122 'z'"),
        ("tiles[0][1]", "0xffff", "65535"),
    ],
)
async def test_sets_a_value(game: Variables, expression: str, value: str, shown: str) -> None:
    await game.set(expression, value)
    assert await game.show(expression) == shown


async def test_setting_some_bits_leaves_those_beside_them(game: Variables) -> None:
    await game.set("world::players[0].coins", "2047")
    assert await game.show("world::players[0].level") == "7"
    assert await game.show("world::players[0].coins") == "2047"
    await game.set("world::players[0].level", "0")
    assert await game.show("world::players[0].coins") == "2047"


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("nobody", "the game has no variable nobody"),
        ("other.c:tiles", "the game has no variable tiles in other.c"),
        ("leader.weight", "leader.weight has no member weight"),
        ("tiles[2]", r"tiles\[2\] goes past the 2 elements there are"),
        ("tiles[-1]", "goes past"),
        ("leader->next->next->lives", "follows a null pointer"),
        ("limit[0]", "takes an element of something that has none"),
        ("limit + 1", "is not .MEMBER or"),
        ("3", "does not start with the name of a variable"),
    ],
)
async def test_says_what_is_wrong_with_a_name(
    game: Variables, expression: str, message: str
) -> None:
    with pytest.raises(VariableError, match=message):
        await game.show(expression)


@pytest.mark.parametrize(
    ("expression", "value", "message"),
    [
        ("world::players[0].lives", "128", "cannot hold '128'"),
        ("world::players[0].coins", "2048", "cannot hold '2048'"),
        ("world::players[0].lives", "many", "'many' is not an integer"),
        ("world::time", "late", "cannot hold 'late'"),
        ("world::players[0].name", "Maximiliano X", "holds at most 11 bytes of text"),
        ("world::players[0]", "3", "is not a single value"),
        ("limit", "3", "is a constant"),
    ],
)
async def test_refuses_what_a_variable_cannot_hold(
    game: Variables, expression: str, value: str, message: str
) -> None:
    before = await game.show(expression)
    with pytest.raises(VariableError, match=message):
        await game.set(expression, value)
    assert await game.show(expression) == before


async def changed(
    game: Variables, expression: str, *changes: tuple[int, bytes]
) -> list[Difference]:
    """What differs in a variable once some bytes in it are others, by how far in they lie."""
    place = await game.find(expression)
    memory = Memory(Image.read(GAME))
    before = await memory.read_memory(place.address, game.size_of(place))
    after = bytearray(before)
    for at, data in changes:
        after[at : at + len(data)] = data
    return await game.differences(place, before, bytes(after))


async def test_the_values_that_differ_in_a_variable_are_told_one_by_one(game: Variables) -> None:
    assert await changed(game, "world::time", (0, bytes(8))) == [Difference("", "1.5", "0")]
    assert await changed(game, "tiles", (2, b"\x09"), (10, b"\x08")) == [
        Difference("[0][1]", "2", "9"),
        Difference("[1][2]", "6", "8"),
    ]
    assert await changed(game, "tiles[1]", (4, b"\x08")) == [Difference("[2]", "6", "8")]
    assert await changed(game, "world::players", (1, b"d"), (16, struct.pack("<f", 7))) == [
        Difference("[0].name", '"Ana"', '"Ada"'),
        Difference("[0].position.y", "-2", "7"),
    ]


async def test_bits_beside_those_that_differ_are_the_same(game: Variables) -> None:
    unused, level = 0b111 << 5, 9

    differences = await changed(game, "world::players[0]", (23, bytes((unused | level,))))

    assert differences == [Difference(".level", "7", "9")]


async def test_what_is_the_same_does_not_differ(game: Variables) -> None:
    assert await changed(game, "world::players") == []


def test_tells_the_games_files_from_its_libraries(dwarf: Dwarf) -> None:
    own = [unit for unit in dwarf.units if unit.is_the_games]
    assert [Path(unit.file).name for unit in own] == ["game.cpp"]


def test_types_keep_their_shape(dwarf: Dwarf) -> None:
    variables = {each.name: each for unit in dwarf.units for each in unit.variables()}
    tiles = dwarf.type_at(variables["tiles"].type)
    assert isinstance(tiles, Array)
    assert tiles.counts == (2, 3)
    assert dwarf.size_of(variables["tiles"].type) == 12
    assert not isinstance(dwarf.type_at(variables["limit"].type), Enumeration)


def test_a_build_without_debugging_information_is_refused(tmp_path: Path) -> None:
    stripped = tmp_path / "stripped.elf"
    stripped.write_bytes(GAME.read_bytes().replace(b".debug_info", b".other_info"))
    with pytest.raises(DwarfError, match="compile the game with -g"):
        Dwarf.read(stripped)
