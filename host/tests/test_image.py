import struct
from pathlib import Path

import pytest

from rc3ds.arm import branch_target
from rc3ds.image import Image, ImageError, Key, Kind, Mode, Relocation
from tests.machine import RELOAD_GAMES, game

SECTION_HEADERS_OFFSET = 32


def test_every_function_and_object_has_its_kind() -> None:
    items = game("second").by_key

    assert items[Key("frame")].kind is Kind.FUNCTION
    assert items[Key("prizes")].kind is Kind.CONSTANT
    assert items[Key("speed")].kind is Kind.VARIABLE
    assert items[Key("score")].size == 4


def test_a_static_local_is_named_after_the_function_that_uses_it() -> None:
    items = game("second").by_key

    assert items[Key("uses in extra", "game.c")].kind is Kind.VARIABLE
    assert items[Key("limits in extra", "game.c")].kind is Kind.CONSTANT


def test_a_build_starts_with_zeros_where_the_file_has_nothing() -> None:
    image = game("first")
    score = image.by_key[Key("score")]

    assert image.read_bytes(score.address, 4) == b"\0\0\0\0"
    assert image.word(score.address) is None


def test_addresses_and_calls_are_told_apart() -> None:
    image = game("first")
    main = image.by_key[Key("main")]
    frame = image.by_key[Key("frame")]
    calls = {
        branch_target(at, image.word(at) or 0)
        for at, kind, _ in image.relocations_in(main.address, main.size)
        if kind is Relocation.BRANCH
    }
    pointers = {
        image.word(at)
        for at, kind, _ in image.relocations_in(frame.address, frame.size)
        if kind is Relocation.ADDRESS
    }

    assert frame.address in calls
    assert pointers == {image.by_key[Key(name)].address for name in ("current", "speed", "score")}


def test_a_functions_data_is_not_code() -> None:
    image = game("first")
    frame = image.by_key[Key("frame")]

    assert image.mode_at(frame.address) is Mode.ARM
    assert image.mode_at(frame.end - 4) is Mode.DATA


def test_the_caller_is_found_from_where_its_call_returns_to() -> None:
    image = game("first")
    main = image.by_key[Key("main")]
    call = next(
        at
        for at, kind, _ in image.relocations_in(main.address, main.size)
        if kind is Relocation.BRANCH
    )

    assert image.caller(call + 4) == main
    assert image.caller(main.address + 4) is None
    assert image.caller(call + 5) is None
    assert image.caller(0x08000000) is None


def test_two_builds_have_different_digests() -> None:
    assert game("first").digest != game("second").digest
    assert game("first").digest == game("first").digest


def test_a_file_that_is_no_game_is_refused_with_the_reason(tmp_path: Path) -> None:
    elf = (RELOAD_GAMES / "first.elf").read_bytes()
    stripped = bytearray(elf)
    struct.pack_into("<H", stripped, 48, 0)
    x86 = bytearray(elf)
    struct.pack_into("<H", x86, 18, 62)
    for name, data, reason in [
        ("text", b"int main(void)", "is not an ELF file"),
        ("x86", bytes(x86), "is not a 32-bit little-endian ARM ELF"),
        ("stripped", bytes(stripped), "has no symbols"),
        ("cut", elf[:0x2000], "cut short|ends inside"),
    ]:
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(ImageError, match=reason):
            Image.read(path)
    with pytest.raises(ImageError, match="cannot read"):
        Image.read(tmp_path / "missing")
