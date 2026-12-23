"""What ARM instructions refer to, and how to have them do the same from another place."""

from __future__ import annotations

import struct

JUMP = 0xE51FF004
"""ldr pc, [pc, #-4]: jumps to the address in the word after it."""
WORD_SIZE = 4
_BRANCH = 0xEA000000
_BRANCH_REACH = 0x02000000
_WORD = struct.Struct("<I")
_SP = 13
_LR = 14
_PC = 15
_ALWAYS = 0xE
_NEVER = 0xF
_LINKS = 0x01000000
"""Set when a branch is a call."""
_UP = 0x00800000
"""Set when a load adds its offset, clear when it takes it away."""


def branch(at: int, target: int) -> int:
    """b target, for the address at."""
    return aimed(_BRANCH, at, target)


def aimed(instruction: int, at: int, target: int) -> int:
    """A branch or call as it goes to target from the address at."""
    return instruction & 0xFF000000 | (target - at - 8) >> 2 & 0x00FFFFFF


def reaches(at: int, target: int) -> bool:
    return -_BRANCH_REACH <= target - (at + 8) < _BRANCH_REACH


def branch_target(address: int, instruction: int) -> int:
    offset = (instruction & 0x00FFFFFF) << 2
    if offset & 0x02000000:
        offset -= 0x04000000
    return (address + 8 + offset) & 0xFFFFFFFF


def is_a_jump(instruction: int) -> bool:
    """Whether an instruction is b, always or on a condition."""
    return is_a_branch(instruction) and not instruction & _LINKS


def is_a_branch(instruction: int) -> bool:
    """Whether an instruction is b or bl, always or on a condition."""
    return instruction & 0x0E000000 == 0x0A000000 and instruction >> 28 != _NEVER


def is_a_call(instruction: int) -> bool:
    """Whether an instruction is bl or blx, also to an address in a register."""
    if instruction >> 28 == _NEVER:
        return instruction & 0x0E000000 == 0x0A000000
    by_register = instruction & 0x0FFFFFF0 == 0x012FFF30
    return by_register or (is_a_branch(instruction) and bool(instruction & _LINKS))


def is_a_store(instruction: int) -> bool:
    """Whether an instruction writes to memory."""
    if instruction >> 28 == _NEVER:
        return False
    kind = instruction >> 25 & 7
    loads = bool(instruction & 0x00100000)
    if kind == 0:
        if instruction & 0x90 != 0x90:
            return False
        size = instruction >> 5 & 3
        if size == 0:
            return bool(instruction & 0x01000000) and not loads
        return not loads and size != 2
    if kind == 3 and instruction & 0x10:
        return False
    if kind == 6:
        moves_two_registers = instruction & 0x01E00000 == 0x00400000
        return not loads and not moves_two_registers
    return kind in (2, 3, 4) and not loads


def is_a_load(instruction: int) -> bool:
    """Whether an instruction reads a value or a list of them from memory."""
    kind = instruction >> 25 & 7
    loads = bool(instruction & 0x00100000) and instruction >> 28 != _NEVER
    if kind == 0:
        is_an_extra = instruction & 0x90 == 0x90 and bool(instruction & 0x60)
        return is_an_extra and (loads or instruction & 0x60 == 0x40)
    return loads and (kind in (2, 4, 6) or (kind == 3 and not instruction & 0x10))


def reserves(instruction: int) -> bool:
    """Whether an instruction is ldrex, which a strex must follow undisturbed."""
    return instruction & 0x0F9000F0 == 0x01900090


def gives_up_a_reservation(instruction: int) -> bool:
    """Whether an instruction is strex."""
    return instruction & 0x0F9000F0 == 0x01800090


def moved_call(instruction: int, at: int, back: int, literal: int) -> tuple[int, int, bytes] | None:
    """Two instructions that do a call from another place, and the address they load.

    The first finds the address that the call returns to back bytes after itself, and the
    second the one it goes to literal bytes after itself. None for a call to Thumb code or
    through lr.
    """
    condition = instruction >> 28
    keep_the_way_back = _load(condition, _LR, back - 8)
    if condition == _NEVER:
        return None
    if is_a_branch(instruction):
        target = _WORD.pack(branch_target(at, instruction))
        return keep_the_way_back, _load(condition, _PC, literal - 8), target
    register = _field(instruction, 0)
    if register in (_LR, _PC):
        return None
    return keep_the_way_back, instruction & ~0x20, b""


def moved(instruction: int, at: int, code: bytes, literal: int) -> tuple[int, bytes] | None:
    """An instruction as it does the same from another place, and what it loads from there.

    at is where it stands, as the first of code. In its new place it finds what it loads
    literal bytes after itself. None when it cannot move, as a call cannot: what it calls
    must return to where it was.
    """
    condition = instruction >> 28
    distance = literal - 8
    if condition == _NEVER:
        return (instruction, b"") if _is_a_preload(instruction) else None
    if is_a_branch(instruction):
        if instruction & _LINKS:
            return None
        return _load(condition, _PC, distance), _WORD.pack(branch_target(at, instruction))
    if instruction & 0x0F7F0000 == 0x051F0000:
        value = _loaded(code, instruction, instruction & 0xFFF, WORD_SIZE)
        register = _field(instruction, 12)
        return None if value is None else (_load(condition, register, distance), value)
    if instruction & 0x0F3F0E00 == 0x0D1F0A00:
        size = 2 * WORD_SIZE if instruction & 0x100 else WORD_SIZE
        value = _loaded(code, instruction, (instruction & 0xFF) * WORD_SIZE, size)
        aimed_up = instruction & ~0xFF | _UP | distance // WORD_SIZE
        return None if value is None else (aimed_up, value)
    if instruction & 0x0FFF0000 in (0x028F0000, 0x024F0000):
        offset = _rotated(instruction & 0xFFF)
        address = at + 8 + (offset if instruction & _UP else -offset) & 0xFFFFFFFF
        return _load(condition, _field(instruction, 12), distance), _WORD.pack(address)
    return None if _uses_its_place(instruction) else (instruction, b"")


def moved_table_jump(instruction: int, at: int) -> bytes | None:
    """Code that jumps through a table as an instruction does from another place, whatever its
    condition is. None if it is no jump by a register from where it stands: add pc, pc, r0,
    lsl #2 or ldr pc, [pc, r0, lsl #2]."""
    is_an_addition = instruction & 0x0FFFF010 == 0x008FF000
    if not is_an_addition and instruction & 0x0FFFF010 != 0x079FF000:
        return None
    index = _field(instruction, 0)
    if index in (_SP, _PC):
        return None
    spare = 0 if index else 1
    look_up = 0xE0800000 if is_an_addition else 0xE7900000
    words = (
        0xE24DD008,  # sub sp, sp, #8
        0xE58D0000 | spare << 12,  # str spare, [sp]
        _load(_ALWAYS, spare, 12),
        look_up | spare << 16 | spare << 12 | instruction & 0xFFF,
        0xE58D0004 | spare << 12,  # str spare, [sp, #4]
        0xE49D0004 | spare << 12,  # pop {spare}
        0xE49DF004,  # pop {pc}
        at + 2 * WORD_SIZE,
    )
    return struct.pack(f"<{len(words)}I", *words)


def _load(condition: int, register: int, distance: int) -> int:
    """ldr register, [pc, #distance]"""
    return condition << 28 | 0x059F0000 | register << 12 | distance


def _loaded(code: bytes, instruction: int, distance: int, size: int) -> bytes | None:
    """What a load relative to the PC reads, when that is part of the code."""
    offset = 8 + (distance if instruction & _UP else -distance)
    return code[offset : offset + size] if 0 <= offset <= len(code) - size else None


def _rotated(immediate: int) -> int:
    by = (immediate >> 8) * 2
    value = immediate & 0xFF
    return (value >> by | value << 32 - by) & 0xFFFFFFFF


def _is_a_preload(instruction: int) -> bool:
    return instruction & 0xFF70F000 == 0xF550F000 and _field(instruction, 16) != _PC


def _uses_its_place(instruction: int) -> bool:
    """Whether an instruction reads the PC or keeps where it returns to."""
    kind = instruction >> 25 & 7
    first, last = _field(instruction, 16), _field(instruction, 0)
    if kind == 0:
        return _register_operation_uses_its_place(instruction)
    if kind == 1:
        moves = instruction >> 21 & 0xF in (0b1101, 0b1111)
        return first == _PC and not moves and instruction & 0x0FB00000 != 0x03200000
    if kind in (2, 3):
        if kind == 3 and instruction & 0x10:
            return False
        stores = not instruction & 0x00100000
        by_register = kind == 3 and last == _PC
        return first == _PC or by_register or (stores and _field(instruction, 12) == _PC)
    if kind == 4:
        stores = not instruction & 0x00100000
        return first == _PC or (stores and bool(instruction & 0x8000))
    return kind == 6 and first == _PC


def _register_operation_uses_its_place(instruction: int) -> bool:
    first, last = _field(instruction, 16), _field(instruction, 0)
    if instruction & 0x90 == 0x90:
        is_a_load_or_store = bool(instruction & 0x60)
        return is_a_load_or_store and first == _PC
    if instruction & 0x01900000 == 0x01000000:
        return instruction & 0x0FFFFFF0 == 0x012FFF30
    moves = instruction >> 21 & 0xF in (0b1101, 0b1111)
    shifted_by = instruction & 0x10 and _field(instruction, 8) == _PC
    return (first == _PC and not moves) or last == _PC or bool(shifted_by)


def _field(instruction: int, at: int) -> int:
    return instruction >> at & 0xF
