"""Where a game goes from an ARM instruction, and where it may have come from."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from rc3ds import arm

_SP, _PC, _CPSR = 13, 15, 16
_ALWAYS, _NEVER = 0xE, 0xF
_WORD = 0xFFFFFFFF


class Target(NamedTuple):
    """Where an instruction leads: to an address, or to the one that the memory there has. The
    address has bit 0 set for Thumb code."""

    address: int
    is_in_memory: bool = False


def runs(condition: int, cpsr: int) -> bool:
    """Whether an instruction with this condition runs with these flags."""
    n, z, c, v = (bool(cpsr >> bit & 1) for bit in (31, 30, 29, 28))
    tests = (z, c, n, v, c and not z, n == v, n == v and not z, True)
    return condition >= _ALWAYS or tests[condition >> 1] != bool(condition & 1)


def following(at: int, instruction: int, registers: Sequence[int]) -> Target:
    """Where the game goes from an instruction, by what its registers hold: r0 to r15, and
    cpsr."""
    after = Target(at + arm.WORD_SIZE)
    values = [*registers[:_PC], at + 2 * arm.WORD_SIZE]
    if instruction >> 28 == _NEVER:
        if not arm.is_a_call(instruction):
            return after
        return Target(arm.branch_target(at, instruction) + (instruction >> 23 & 2) | 1)
    if not runs(instruction >> 28, registers[_CPSR]):
        return after
    if arm.is_a_branch(instruction):
        return Target(arm.branch_target(at, instruction))
    if instruction & 0x0FFFFFD0 == 0x012FFF10:
        return Target(values[instruction & 0xF])
    if not goes_anywhere(instruction):
        return after
    kind = instruction >> 25 & 7
    if kind == 4:
        return Target(_last_of_a_list(instruction, values), is_in_memory=True)
    if kind in (2, 3):
        return Target(_address(instruction, values), is_in_memory=True)
    return Target(_result(instruction, values, registers[_CPSR]))


def goes_anywhere(instruction: int) -> bool:
    """Whether an instruction may go to an address that it does not tell itself: a return, or a
    jump through a register or a table."""
    if instruction >> 28 == _NEVER:
        return False
    if instruction & 0x0FFFFFD0 == 0x012FFF10:
        return True
    kind = instruction >> 25 & 7
    if kind == 4:
        return bool(instruction & 0x00100000) and bool(instruction >> _PC & 1)
    if instruction >> 12 & 0xF != _PC:
        return False
    if kind in (2, 3):
        return arm.is_a_load(instruction)
    if kind not in (0, 1) or (kind == 0 and instruction & 0x90 == 0x90):
        return False
    operation = instruction >> 21 & 0xF
    return not 0b1000 <= operation < 0b1100


def is_a_return(instruction: int) -> bool:
    """Whether an instruction goes where lr told, or what the stack keeps of it."""
    if instruction & 0x0FFFFFFF in (0x012FFF1E, 0x01A0F00E):
        return True
    is_a_pop = instruction >> 16 & 0xF == _SP and instruction >> 25 & 7 in (2, 4)
    return is_a_pop and goes_anywhere(instruction)


def goes_on(instruction: int) -> bool:
    """Whether the next instruction may come after this one, a call counted as one."""
    if instruction >> 28 != _ALWAYS or arm.is_a_call(instruction):
        return True
    return not (arm.is_a_branch(instruction) or goes_anywhere(instruction))


def _last_of_a_list(instruction: int, values: Sequence[int]) -> int:
    """Where ldm finds the last register of its list, which is pc."""
    base = values[instruction >> 16 & 0xF]
    count = (instruction & 0xFFFF).bit_count()
    before, up = instruction >> 24 & 1, instruction >> 23 & 1
    if up:
        return base + arm.WORD_SIZE * (count - 1 + before) & _WORD
    return base - arm.WORD_SIZE * before & _WORD


def _address(instruction: int, values: Sequence[int]) -> int:
    base = values[instruction >> 16 & 0xF]
    if not instruction >> 24 & 1:
        return base
    by_register = instruction >> 25 & 1
    offset = _shifted(instruction, values, 0) if by_register else instruction & 0xFFF
    return (base + offset if instruction >> 23 & 1 else base - offset) & _WORD


def _result(instruction: int, values: Sequence[int], cpsr: int) -> int:
    carry = cpsr >> 29 & 1
    first = values[instruction >> 16 & 0xF]
    if instruction >> 25 & 1:
        value, turn = instruction & 0xFF, 2 * (instruction >> 8 & 0xF)
        second = (value >> turn | value << 32 - turn) & _WORD
    else:
        second = _shifted(instruction, values, carry)
    results = {
        0: first & second,
        1: first ^ second,
        2: first - second,
        3: second - first,
        4: first + second,
        5: first + second + carry,
        6: first - second - 1 + carry,
        7: second - first - 1 + carry,
        12: first | second,
        13: second,
        14: first & ~second,
        15: ~second,
    }
    return results[instruction >> 21 & 0xF] & _WORD


def _shifted(instruction: int, values: Sequence[int], carry: int) -> int:
    value = values[instruction & 0xF]
    kind = instruction >> 5 & 3
    by_register = bool(instruction >> 4 & 1)
    amount = values[instruction >> 8 & 0xF] & 0xFF if by_register else instruction >> 7 & 0x1F
    if by_register and amount == 0:
        return value
    if kind == 0:
        return value << amount & _WORD
    signed = value - (1 << 32) if value >> 31 else value
    if kind == 1:
        return value >> (amount or 32)
    if kind == 2:
        return signed >> (amount or 32) & _WORD
    if not by_register and amount == 0:
        return carry << 31 | value >> 1
    amount %= 32
    return (value >> amount | value << 32 - amount) & _WORD
