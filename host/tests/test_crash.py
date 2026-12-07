import struct

from rc3ds.crash import describe, general_registers, stack_words
from rc3ds.protocol.messages import CrashKind, CrashReportResponse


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
