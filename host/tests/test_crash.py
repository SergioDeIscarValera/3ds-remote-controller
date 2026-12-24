import struct
from collections.abc import Iterable
from pathlib import Path

import pytest

from rc3ds.crash import (
    Symbols,
    describe,
    general_registers,
    headline,
    stack_words,
    symbolicate,
)
from rc3ds.protocol.messages import CrashKind, CrashReportResponse
from rc3ds.symbols import Elf, Place
from tests.test_symbols import THUMB_BL, thumb, write_elf


def report(
    kind: CrashKind, *, message: str = "", stack: bytes = b"", sp: int = 0x0FFFFF00
) -> CrashReportResponse:
    return CrashReportResponse(
        kind,
        0x10,
        0x805,
        *(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12),
        sp,
        0x00100AB0,
        0x00100ABC,
        0x20000010,
        message,
        stack,
    )


def words(*values: int) -> bytes:
    return struct.pack(f"<{len(values)}I", *values)


def test_the_general_registers_come_in_order() -> None:
    assert general_registers(report(CrashKind.DATA_ABORT)) == tuple(range(13))


def test_the_stack_is_read_as_little_endian_words_without_a_partial_one() -> None:
    crashed = report(CrashKind.DATA_ABORT, stack=words(1, 0x00100300) + b"\xff\xff")

    assert stack_words(crashed) == (1, 0x00100300)


def test_a_cpu_exception_shows_its_fault_and_every_register() -> None:
    lines = describe(report(CrashKind.DATA_ABORT, stack=words(7))).splitlines()

    assert lines == [
        "data abort: the CPU read or wrote an address it cannot reach",
        "fault address 0x00000010, status 0x805",
        "",
        "pc   0x00100abc  lr   0x00100ab0  sp   0x0fffff00  cpsr 0x20000010",
        "r0   0x00000000  r1   0x00000001  r2   0x00000002  r3   0x00000003",
        "r4   0x00000004  r5   0x00000005  r6   0x00000006  r7   0x00000007",
        "r8   0x00000008  r9   0x00000009  r10  0x0000000a  r11  0x0000000b",
        "r12  0x0000000c",
        "",
        "stack, 4 bytes from sp:",
        "0x0fffff00  00000007",
    ]


def test_a_gpu_that_hangs_tells_which_command_it_did_not_finish() -> None:
    stuck = "the GPU did not finish command 1 of 2 in 2 s: a command list of 96 bytes at 0x14001000"
    hung = report(CrashKind.GPU_HANG, message=stuck)

    assert describe(hung).splitlines()[:2] == [
        "GPU hang: the GPU never finished what the game gave it to draw",
        stuck,
    ]


@pytest.mark.parametrize(
    ("crashed", "expected"),
    [
        (report(CrashKind.ASSERTION, message='assertion "x" failed'), 'assertion "x" failed'),
        (
            report(CrashKind.DATA_ABORT),
            "data abort: the CPU read or wrote an address it cannot reach",
        ),
    ],
)
def test_a_crash_fits_in_a_line(crashed: CrashReportResponse, expected: str) -> None:
    assert headline(crashed) == expected


def test_an_assertion_shows_its_message_and_only_the_registers_it_knows() -> None:
    lines = describe(report(CrashKind.ASSERTION, message='assertion "x" failed')).splitlines()

    assert lines == [
        "failed assertion",
        'assertion "x" failed',
        "",
        "pc   0x00100abc  lr   0x00100ab0  sp   0x0fffff00  (pc is the call that reported it)",
        "",
        "no stack could be read",
    ]


def test_repeated_stack_rows_collapse_but_the_last_row_stays() -> None:
    stack = words(1, 2, 3, 4) + words(0, 0, 0, 0) * 3 + words(0, 0, 0, 0)
    lines = describe(report(CrashKind.ABORT, stack=stack, sp=0x1000)).splitlines()

    assert lines[lines.index("stack, 80 bytes from sp:") + 1 :] == [
        "0x00001000  00000001 00000002 00000003 00000004",
        "0x00001010  00000000 00000000 00000000 00000000",
        "*",
        "0x00001040  00000000 00000000 00000000 00000000",
    ]


def test_a_short_last_row_shows_what_there_is() -> None:
    lines = describe(report(CrashKind.ABORT, stack=words(*range(6)), sp=0)).splitlines()

    assert lines[-2:] == [
        "0x00000000  00000000 00000001 00000002 00000003",
        "0x00000010  00000004 00000005",
    ]


def elf_with_calls_before(tmp_path: Path, *return_addresses: int) -> Elf:
    calls = {address - 4: struct.pack("<I", 0xEB000000) for address in return_addresses}
    return Elf.read(write_elf(tmp_path / "game.elf", calls))


class Located:
    """An ELF's code, with each address at a place named after it."""

    def __init__(self, elf: Elf) -> None:
        self._elf = elf

    def follows_call(self, return_address: int) -> bool:
        return self._elf.follows_call(return_address)

    def places(self, addresses: Iterable[int]) -> dict[int, tuple[Place, ...]]:
        return {address: (Place(f"at_{address:x}", "/src/game.c", 1),) for address in addresses}


def test_symbols_cover_pc_lr_and_the_return_addresses_on_the_stack(tmp_path: Path) -> None:
    elf = elf_with_calls_before(tmp_path, 0x00100AB0, 0x00100300)
    crashed = report(CrashKind.DATA_ABORT, stack=words(0x00100300, 0x00100400, 0x00100300))

    found = symbolicate(crashed, Located(elf))

    assert found.calls == ((0x0FFFFF00, 0x00100300), (0x0FFFFF08, 0x00100300))
    assert found.places == {
        0x00100ABC: (Place("at_100abc", "/src/game.c", 1),),
        0x00100AB0: (Place("at_100aaf", "/src/game.c", 1),),
        0x00100300: (Place("at_1002ff", "/src/game.c", 1),),
    }


def test_a_thumb_return_address_is_looked_up_inside_the_call(tmp_path: Path) -> None:
    elf = Elf.read(write_elf(tmp_path / "game.elf", {0x00100100: thumb(*THUMB_BL)}))
    crashed = report(CrashKind.DATA_ABORT, stack=words(0x00100105))

    found = symbolicate(crashed, Located(elf))

    assert found.places[0x00100105] == (Place("at_100103", "/src/game.c", 1),)


def test_lr_that_no_call_returns_to_is_not_located(tmp_path: Path) -> None:
    elf = elf_with_calls_before(tmp_path)

    found = symbolicate(report(CrashKind.DATA_ABORT), Located(elf))

    assert list(found.places) == [0x00100ABC]


def test_an_assertion_locates_only_pc_from_its_registers(tmp_path: Path) -> None:
    elf = elf_with_calls_before(tmp_path, 0x00100AB0)

    found = symbolicate(report(CrashKind.ASSERTION), Located(elf))

    assert list(found.places) == [0x00100ABC]


def test_the_source_lines_come_before_the_stack(tmp_path: Path) -> None:
    elf = elf_with_calls_before(tmp_path, 0x00100AB0, 0x00100300)
    crashed = report(CrashKind.DATA_ABORT, stack=words(0x00100300))
    found = Symbols(
        {
            0x00100ABC: (Place("inner", "/src/a.c", 3), Place("outer", "/src/a.c", 9)),
            0x00100AB0: (Place("outer", "/src/a.c", 8),),
            0x00100300: (Place(None, None, None),),
        },
        symbolicate(crashed, Located(elf)).calls,
    )

    lines = describe(crashed, found).splitlines()

    start = lines.index("pc  inner at /src/a.c:3")
    assert lines[start : start + 7] == [
        "pc  inner at /src/a.c:3",
        "    inlined into outer at /src/a.c:9",
        "lr  outer at /src/a.c:8",
        "",
        "return addresses on the stack, innermost first; "
        "some may be left over from calls that already returned:",
        "0x0fffff00  0x00100300  unknown",
        "",
    ]
    assert lines[start + 7] == "stack, 4 bytes from sp:"


def test_no_calls_on_the_stack_is_said(tmp_path: Path) -> None:
    crashed = report(CrashKind.ABORT)
    found = symbolicate(crashed, Located(elf_with_calls_before(tmp_path)))

    lines = describe(crashed, found).splitlines()

    assert lines[lines.index("pc  at_100abc at /src/game.c:1") + 1] == "no calls found on the stack"
