"""Puts a crash report from the probe into words a person or an agent can act on."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

from rc3ds.protocol.messages import CrashKind, CrashReportResponse
from rc3ds.running_code import Code
from rc3ds.symbols import Place, describe_places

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
    CrashKind.GPU_HANG: "GPU hang: the GPU never finished what the game gave it to draw",
}
_HAS_FAULT_ADDRESS = (CrashKind.PREFETCH_ABORT, CrashKind.DATA_ABORT)
_CPU_EXCEPTIONS = (*_HAS_FAULT_ADDRESS, CrashKind.UNDEFINED_INSTRUCTION, CrashKind.VFP)


@dataclass(frozen=True, slots=True)
class Symbols:
    """Where the crash happened in the source, for a report and the game's code."""

    places: Mapping[int, tuple[Place, ...]]
    """By address as the report shows it: pc, lr, and each return address in calls."""
    calls: tuple[tuple[int, int], ...]
    """Where on the stack a return address was found, and the address, innermost first."""


def symbolicate(report: CrashReportResponse, code: Code) -> Symbols:
    """Locates pc, lr when a call returns there, and the stack words that do the same.

    A return address is looked up one byte back, inside the call, so the line
    is the call's and not the one after it.
    """
    lookups = {report.pc: report.pc}
    if report.kind in _CPU_EXCEPTIONS and code.follows_call(report.lr):
        lookups[report.lr] = _inside_the_call(report.lr)
    calls = tuple(
        (report.sp + index * _WORD, word)
        for index, word in enumerate(stack_words(report))
        if code.follows_call(word)
    )
    for _, word in calls:
        lookups[word] = _inside_the_call(word)
    located = code.places(lookups.values())
    return Symbols({shown: located[looked] for shown, looked in lookups.items()}, calls)


def _inside_the_call(return_address: int) -> int:
    return (return_address & ~1) - 1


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


def headline(report: CrashReportResponse) -> str:
    """How the game crashed, in one line."""
    return report.message or _KINDS.get(report.kind, report.kind.name.lower())


def describe(
    report: CrashReportResponse, symbols: Symbols | None = None, *, stack: bool = True
) -> str:
    """What happened and where, with the words on the stack unless they are not wanted."""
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
    if symbols is not None:
        lines.extend(_source_lines(report, symbols))
        lines.append("")
    if stack:
        lines.extend(_stack_lines(report))
    return "\n".join(lines)


def _source_lines(report: CrashReportResponse, symbols: Symbols) -> list[str]:
    lines = _named("pc", symbols, report.pc)
    if report.kind in _CPU_EXCEPTIONS and report.lr in symbols.places:
        lines.extend(_named("lr", symbols, report.lr))
    if not symbols.calls:
        lines.append("no calls found on the stack")
        return lines
    lines.append("")
    lines.append(
        "return addresses on the stack, innermost first; "
        "some may be left over from calls that already returned:"
    )
    for where, address in symbols.calls:
        lines.extend(_named(f"{where:#010x}  {address:#010x}", symbols, address))
    return lines


def _named(label: str, symbols: Symbols, address: int) -> list[str]:
    first, *inlined = describe_places(symbols.places, address)
    indent = " " * (len(label) + 2)
    return [f"{label}  {first}", *(indent + line for line in inlined)]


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
