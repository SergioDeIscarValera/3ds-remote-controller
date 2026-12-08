import stat
import struct
import sys
from pathlib import Path

import pytest

from rc3ds import symbols
from rc3ds.symbols import Elf, Place, SymbolsError, describe_places, find_addr2line, locate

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
INLINED = 0x00100777
"""The fake addr2line answers this address with a function inlined into another."""
UNKNOWN = 0x00100999
"""The fake addr2line knows nothing about this address."""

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


def fake_addr2line(directory: Path) -> Path:
    """Answers each address as function_<address> at /src/game.c:<low 12 bits>, in -a form."""
    program = directory / "fake-addr2line"
    program.write_text(
        f"""#!{sys.executable}
import sys
arguments = sys.argv[1:]
if arguments[:5] != ["-a", "-f", "-i", "-C", "-e"]:
    sys.exit("unexpected options " + " ".join(arguments))
for text in arguments[6:]:
    address = int(text, 16)
    print(f"0x{{address:08x}}")
    if address == {UNKNOWN}:
        print("??")
        print("??:0")
        continue
    print(f"function_{{address:x}}")
    print(f"/src/game.c:{{address & 0xFFF}} (discriminator 1)")
    if address == {INLINED}:
        print("caller")
        print("/src/main.c:12")
"""
    )
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return program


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


def test_addresses_are_located_with_inlined_calls_and_unknowns(tmp_path: Path) -> None:
    elf = write_elf(tmp_path / "game.elf", {})
    program = str(fake_addr2line(tmp_path))

    places = locate(elf, [CODE + 0x10, INLINED, UNKNOWN, CODE + 0x10], program)

    assert places == {
        CODE + 0x10: (Place("function_100010", "/src/game.c", 0x10),),
        INLINED: (
            Place("function_100777", "/src/game.c", 0x777),
            Place("caller", "/src/main.c", 12),
        ),
        UNKNOWN: (Place(None, None, None),),
    }


def test_no_addresses_need_no_addr2line(tmp_path: Path) -> None:
    assert locate(tmp_path / "game.elf", [], str(tmp_path / "missing")) == {}


def test_a_missing_addr2line_is_reported(tmp_path: Path) -> None:
    with pytest.raises(SymbolsError, match="cannot run"):
        locate(tmp_path / "game.elf", [CODE], str(tmp_path / "missing"))


def test_a_failing_addr2line_is_reported(tmp_path: Path) -> None:
    program = tmp_path / "failing"
    program.write_text(f"#!{sys.executable}\nimport sys\nsys.exit('no such file')\n")
    program.chmod(0o755)

    with pytest.raises(SymbolsError, match="failed: no such file"):
        locate(tmp_path / "game.elf", [CODE], str(program))


def test_an_answer_short_of_the_addresses_is_refused(tmp_path: Path) -> None:
    program = tmp_path / "short"
    program.write_text(f"#!{sys.executable}\nprint('0x00100000')\nprint('main')\nprint('a.c:1')\n")
    program.chmod(0o755)

    with pytest.raises(SymbolsError, match="did not answer for every address"):
        locate(tmp_path / "game.elf", [CODE, CODE + 4], str(program))


def test_an_answer_without_an_address_first_is_refused(tmp_path: Path) -> None:
    program = tmp_path / "bare"
    program.write_text(f"#!{sys.executable}\nprint('main')\nprint('a.c:1')\n")
    program.chmod(0o755)

    with pytest.raises(SymbolsError, match="cannot read addr2line's answer"):
        locate(tmp_path / "game.elf", [CODE], str(program))


def test_addr2line_comes_from_the_variable_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(symbols.ADDR2LINE_VARIABLE, "/opt/addr2line")
    monkeypatch.setenv("DEVKITARM", str(tmp_path))

    assert find_addr2line() == "/opt/addr2line"


def test_addr2line_comes_from_devkitarm_next(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    program = tmp_path / "bin" / symbols.ADDR2LINE
    program.parent.mkdir()
    program.write_text("")
    monkeypatch.delenv(symbols.ADDR2LINE_VARIABLE, raising=False)
    monkeypatch.setenv("DEVKITARM", str(tmp_path))

    assert find_addr2line() == str(program)


def test_addr2line_comes_from_path_last(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    program = tmp_path / symbols.ADDR2LINE
    program.write_text("")
    program.chmod(0o755)
    monkeypatch.delenv(symbols.ADDR2LINE_VARIABLE, raising=False)
    monkeypatch.setenv("DEVKITARM", str(tmp_path / "missing"))
    monkeypatch.setenv("PATH", str(tmp_path))

    assert find_addr2line() == str(program)


def test_without_addr2line_the_error_says_how_to_get_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(symbols.ADDR2LINE_VARIABLE, raising=False)
    monkeypatch.delenv("DEVKITARM", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(SymbolsError, match="install devkitARM"):
        find_addr2line()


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
