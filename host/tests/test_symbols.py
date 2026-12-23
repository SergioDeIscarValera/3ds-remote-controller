import struct
from collections.abc import Iterable
from pathlib import Path

import pytest

from rc3ds.symbols import Elf, Place, SymbolsError, describe_places, locate

CODE = 0x00100000
ARM_BL = 0xEB000000
ARM_BL_IF_EQUAL = 0x0B000000
ARM_BLX_IMMEDIATE = 0xFA000000
ARM_BLX_REGISTER = 0xE12FFF33
ARM_NOP = 0xE1A00000
THUMB_BL = (0xF000, 0xF800)
THUMB_BLX_IMMEDIATE = (0xF000, 0xE800)
THUMB_BLX_REGISTER = 0x4798
THUMB_NOP = 0xBF00
LINES = Path(__file__).parent / "data" / "lines"
"""Builds with what addr2line of binutils 2.45 tells of each of their instructions."""

_PT_LOAD = 1
_READ_EXECUTE = 5
_READ_WRITE = 6


def build_elf(
    segments: list[tuple[int, bytes, int]],
    *,
    elf_class: int = 1,
    byte_order: int = 1,
    machine: int = 40,
) -> bytes:
    """An ELF with a program header table and nothing else, each segment (address, data, flags)."""
    header_size, entry_size = 52, 32
    table = header_size
    data_start = table + entry_size * len(segments)
    header = (
        b"\x7fELF"
        + bytes((elf_class, byte_order, 1))
        + bytes(9)
        + struct.pack(
            "<HHIIIIIHHHHHH",
            2,
            machine,
            1,
            CODE,
            table,
            0,
            0,
            header_size,
            entry_size,
            len(segments),
            0,
            0,
            0,
        )
    )
    entries = b""
    contents = b""
    for address, data, flags in segments:
        offset = data_start + len(contents)
        entries += struct.pack(
            "<8I", _PT_LOAD, offset, address, address, len(data), len(data), flags, 0x1000
        )
        contents += data
    return header + entries + contents


def code_with(instructions: dict[int, bytes], size: int = 0x1000) -> bytes:
    """size bytes of ARM no-ops from CODE, with the given bytes at their addresses."""
    code = bytearray(struct.pack("<I", ARM_NOP) * (size // 4))
    for address, encoded in instructions.items():
        start = address - CODE
        code[start : start + len(encoded)] = encoded
    return bytes(code)


def arm(instruction: int) -> bytes:
    return struct.pack("<I", instruction)


def thumb(*halfwords: int) -> bytes:
    return struct.pack(f"<{len(halfwords)}H", *halfwords)


def write_elf(path: Path, instructions: dict[int, bytes]) -> Path:
    path.write_bytes(build_elf([(CODE, code_with(instructions), _READ_EXECUTE)]))
    return path


def fake_places(elf: Path, addresses: Iterable[int]) -> dict[int, tuple[Place, ...]]:
    """Every address as function_<address> at /src/game.c:<low 12 bits>."""
    return {
        address: (Place(f"function_{address:x}", "/src/game.c", address & 0xFFF),)
        for address in addresses
    }


def test_only_executable_loaded_segments_are_code(tmp_path: Path) -> None:
    path = tmp_path / "game.elf"
    path.write_bytes(
        build_elf(
            [
                (CODE, b"\x00" * 8, _READ_EXECUTE),
                (0x00200000, b"\x00" * 8, _READ_WRITE),
            ]
        )
    )

    elf = Elf.read(path)

    assert elf.contains_code(CODE + 7)
    assert not elf.contains_code(CODE + 8)
    assert not elf.contains_code(0x00200000)


@pytest.mark.parametrize(
    ("data", "complaint"),
    [
        (b"MZ" + bytes(60), "is not an ELF file"),
        (build_elf([], elf_class=2), "32-bit little-endian"),
        (build_elf([], byte_order=2), "32-bit little-endian"),
        (build_elf([(CODE, b"\x00" * 4, _READ_EXECUTE)], machine=3), "not built for ARM"),
        (build_elf([(CODE, b"\x00" * 4, _READ_WRITE)]), "has no code"),
        (build_elf([(CODE, b"\x00" * 64, _READ_EXECUTE)])[:-1], "ends inside a segment"),
        (build_elf([(CODE, b"\x00" * 4, _READ_EXECUTE)])[:60], "malformed program header"),
    ],
)
def test_a_file_that_is_not_a_3ds_game_is_refused(
    tmp_path: Path, data: bytes, complaint: str
) -> None:
    path = tmp_path / "game.elf"
    path.write_bytes(data)

    with pytest.raises(SymbolsError, match=complaint):
        Elf.read(path)


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SymbolsError, match="cannot read"):
        Elf.read(tmp_path / "missing.elf")


@pytest.mark.parametrize(
    ("call", "return_address"),
    [
        (arm(ARM_BL), CODE + 0x104),
        (arm(ARM_BL_IF_EQUAL), CODE + 0x104),
        (arm(ARM_BLX_IMMEDIATE), CODE + 0x104),
        (arm(ARM_BLX_REGISTER), CODE + 0x104),
        (thumb(*THUMB_BL), CODE + 0x104 | 1),
        (thumb(*THUMB_BLX_IMMEDIATE), CODE + 0x104 | 1),
        (thumb(THUMB_NOP, THUMB_BLX_REGISTER), CODE + 0x104 | 1),
    ],
)
def test_an_address_after_a_call_is_a_return_address(
    tmp_path: Path, call: bytes, return_address: int
) -> None:
    elf = Elf.read(write_elf(tmp_path / "game.elf", {CODE + 0x100: call}))

    assert elf.follows_call(return_address)


@pytest.mark.parametrize(
    "address",
    [
        CODE + 0x104,
        CODE + 0x104 | 1,
        CODE + 0x102,
        CODE,
        CODE + 1,
        CODE + 0x1000,
        0x00000004,
    ],
    ids=["arm", "thumb", "unaligned", "start", "thumb-start", "end", "elsewhere"],
)
def test_an_address_after_anything_else_is_not(tmp_path: Path, address: int) -> None:
    elf = Elf.read(write_elf(tmp_path / "game.elf", {}))

    assert not elf.follows_call(address)


def told_by_addr2line(build: str) -> dict[int, list[str]]:
    """The lines of every instruction, innermost first."""
    told: dict[int, list[str]] = {}
    for line in (LINES / f"{build}.lines").read_text().splitlines():
        if line.startswith("0x"):
            lines = told[int(line, 16)] = []
        elif ":" in line and (line.startswith("/") or line.startswith("??")):
            lines.append(line.split(" (discriminator")[0])
    return told


@pytest.mark.parametrize("build", ["dwarf5", "dwarf4"])
def test_every_instruction_comes_from_the_lines_that_addr2line_tells(build: str) -> None:
    told = told_by_addr2line(build)

    places = locate(LINES / f"{build}.elf", told)

    assert len(told) > 60
    for address, lines in told.items():
        found = [
            "??:?" if each.line is None else f"{each.file}:{each.line}" for each in places[address]
        ]
        assert found == lines, hex(address)


def test_an_inlined_call_adds_the_function_that_makes_it() -> None:
    elf = LINES / "dwarf5.elf"
    halved = next(at for at, lines in told_by_addr2line("dwarf5").items() if len(lines) == 3)

    assert locate(elf, [halved, halved])[halved] == (
        Place("halved", "/game/math.h", 3),
        Place("game::nudged", "/game/game.cpp", 15),
        Place("game::Ball::step", "/game/game.cpp", 25),
    )


def test_a_function_without_lines_still_has_its_name() -> None:
    elf = LINES / "dwarf5.elf"

    assert locate(elf, [CODE, 0x00900000]) == {
        CODE: (Place("counted", None, None),),
        0x00900000: (Place(None, None, None),),
    }


def test_an_elf_without_debugging_information_gives_no_places(tmp_path: Path) -> None:
    elf = write_elf(tmp_path / "game.elf", {})

    assert locate(elf, [CODE]) == {CODE: (Place(None, None, None),)}


def test_no_addresses_need_no_elf(tmp_path: Path) -> None:
    assert locate(tmp_path / "missing.elf", []) == {}


def test_debugging_information_cut_short_is_refused(tmp_path: Path) -> None:
    data = bytearray((LINES / "dwarf5.elf").read_bytes())
    headers = struct.unpack_from("<I", data, 32)[0]
    count, names = struct.unpack_from("<HH", data, 48)
    strings = struct.unpack_from("<I", data, headers + 40 * names + 16)[0]
    for header in range(headers, headers + 40 * count, 40):
        name = strings + struct.unpack_from("<I", data, header)[0]
        if data[name:].startswith(b".debug_line\0"):
            struct.pack_into("<I", data, header + 20, 40)
    cut = tmp_path / "game.elf"
    cut.write_bytes(data)

    with pytest.raises(SymbolsError, match="cannot read"):
        locate(cut, [CODE + 0x10])


@pytest.mark.parametrize(
    ("place", "text"),
    [
        (Place("main", "/src/main.c", 12), "main at /src/main.c:12"),
        (Place("main", "/src/main.c", None), "main at /src/main.c"),
        (Place("exit", None, None), "exit"),
        (Place(None, "/src/main.c", 3), "in /src/main.c:3"),
        (Place(None, None, None), "unknown"),
    ],
)
def test_a_place_reads_as_function_and_line(place: Place, text: str) -> None:
    assert str(place) == text


def test_places_read_innermost_first() -> None:
    places = {CODE: (Place("inner", "/a.c", 1), Place("outer", "/b.c", 2))}

    assert describe_places(places, CODE) == ["inner at /a.c:1", "inlined into outer at /b.c:2"]
    assert describe_places(places, CODE + 4) == ["unknown"]
