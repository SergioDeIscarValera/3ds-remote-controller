"""Puts a crash report from the probe into words a person or an agent can act on."""

from __future__ import annotations

import struct

from rc3ds.protocol.messages import CrashKind, CrashReportResponse

_WORD = 4
_WORDS_PER_LINE = 4
_REGISTERS_PER_LINE = 4
_KINDS = {
    CrashKind.PREFETCH_ABORT: "prefetch abort: the CPU jumped to an address it cannot run",
    CrashKind.DATA_ABORT: "data abort: the CPU read or wrote an address it cannot reach",
    CrashKind.UNDEFINED_INSTRUCTION: "undefined instruction",
    CrashKind.VFP: "floating point exception",
    CrashKind.ASSERTION: "failed assertion",
    CrashKind.ABORT: "abort() called",
}
_HAS_FAULT_ADDRESS = (CrashKind.PREFETCH_ABORT, CrashKind.DATA_ABORT)
_CPU_EXCEPTIONS = (*_HAS_FAULT_ADDRESS, CrashKind.UNDEFINED_INSTRUCTION, CrashKind.VFP)


def general_registers(report: CrashReportResponse) -> tuple[int, ...]:
    return (
        report.r0,
        report.r1,
        report.r2,
        report.r3,
        report.r4,
        report.r5,
        report.r6,
        report.r7,
        report.r8,
        report.r9,
        report.r10,
        report.r11,
        report.r12,
    )


def stack_words(report: CrashReportResponse) -> tuple[int, ...]:
    """The stack from sp up, as little-endian words; a trailing partial word is left out."""
    whole = len(report.stack) - len(report.stack) % _WORD
    return tuple(word for (word,) in struct.iter_unpack("<I", report.stack[:whole]))


def describe(report: CrashReportResponse) -> str:
    lines = [_KINDS.get(report.kind, report.kind.name.lower())]
    if report.kind in _HAS_FAULT_ADDRESS:
        lines.append(f"fault address {report.fault_address:#010x}, status {report.status:#x}")
    if report.message:
        lines.append(report.message)
    lines.append("")
    if report.kind in _CPU_EXCEPTIONS:
        lines.extend(_register_lines(report))
    else:
        lines.append(
            f"pc   {report.pc:#010x}  lr   {report.lr:#010x}  sp   {report.sp:#010x}"
            "  (pc is the call that reported it)"
        )
    lines.append("")
    lines.extend(_stack_lines(report))
    return "\n".join(lines)


def _register_lines(report: CrashReportResponse) -> list[str]:
    lines = [
        f"pc   {report.pc:#010x}  lr   {report.lr:#010x}  "
        f"sp   {report.sp:#010x}  cpsr {report.cpsr:#010x}"
    ]
    registers = general_registers(report)
    for first in range(0, len(registers), _REGISTERS_PER_LINE):
        lines.append(
            "  ".join(
                f"{f'r{index}':<4} {registers[index]:#010x}"
                for index in range(first, min(first + _REGISTERS_PER_LINE, len(registers)))
            )
        )
    return lines


def _stack_lines(report: CrashReportResponse) -> list[str]:
    """A hexdump of the stack, where "*" stands for rows repeating the one above."""
    words = stack_words(report)
    if not words:
        return ["no stack could be read"]
    lines = [f"stack, {len(words) * _WORD} bytes from sp:"]
    previous: tuple[int, ...] | None = None
    for first in range(0, len(words), _WORDS_PER_LINE):
        row = words[first : first + _WORDS_PER_LINE]
        if row == previous and first + _WORDS_PER_LINE < len(words):
            if lines[-1] != "*":
                lines.append("*")
            continue
        previous = row
        address = report.sp + first * _WORD
        lines.append(f"{address:#010x}  " + " ".join(f"{word:08x}" for word in row))
    return lines
