"""Which registers ARM instructions read and write, to follow a value back to where the code
worked it out.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence

from rc3ds import arm

FIRST_SINGLE = 32
"""s0; those of the core come before, and a double is two singles."""
_LR, _PC = 14, 15
_NOT_KEPT_BY_A_CALL = frozenset({0, 1, 2, 3, 12, _LR, *range(FIRST_SINGLE, FIRST_SINGLE + 16)})
_ALWAYS = 0xE
_COMPARISONS = range(0b1000, 0b1100)
_VFP = (10, 11)


def stored(instruction: int) -> frozenset[int]:
    """The registers whose content a store writes to memory."""
    kind = instruction >> 25 & 7
    if kind == 4:
        return frozenset(index for index in range(16) if instruction >> index & 1)
    if kind == 6:
        return _floating_list(instruction)
    first = _field(instruction, 12)
    is_a_double = kind == 0 and instruction & 0xF0 == 0xF0
    return frozenset({first, first + 1} if is_a_double else {first})


def written(instruction: int) -> frozenset[int]:
    """The registers that an instruction may change; none for one that is not known."""
    if arm.is_a_call(instruction):
        return _NOT_KEPT_BY_A_CALL
    if arm.is_a_branch(instruction) or instruction >> 28 == 0xF:
        return frozenset()
    if arm.gives_up_a_reservation(instruction):
        return frozenset({_field(instruction, 12)})
    given = frozenset() if arm.is_a_store(instruction) else _given(instruction)
    return given | _moved_on(instruction)


def _given(instruction: int) -> frozenset[int]:
    kind = instruction >> 25 & 7
    if kind in (0, 1):
        return _by_an_operation(instruction)
    if kind == 2 or (kind == 3 and not instruction & 0x10):
        return frozenset({_field(instruction, 12)})
    if kind == 3:
        multiplies = instruction & 0x0F800000 == 0x07000000
        return frozenset({_field(instruction, 16 if multiplies else 12)})
    if kind == 4:
        return frozenset(index for index in range(16) if instruction >> index & 1)
    if instruction >> 8 & 0xF not in _VFP:
        reads_a_coprocessor = kind == 7 and instruction & 0x01100010 == 0x00100010
        return frozenset({_field(instruction, 12)} if reads_a_coprocessor else ())
    return _by_two_moves_or_a_load(instruction) if kind == 6 else _by_floating_point(instruction)


def _moved_on(instruction: int) -> frozenset[int]:
    """The address of a load or a store, when that goes on past what it moved."""
    kind = instruction >> 25 & 7
    before, back = instruction & 0x01000000, instruction & 0x00200000
    is_an_extra = kind == 0 and instruction & 0x90 == 0x90 and instruction & 0x60
    if is_an_extra or kind == 2 or (kind == 3 and not instruction & 0x10):
        moves_on = back or not before
    else:
        moves_on = back and (kind == 4 or (kind == 6 and instruction >> 8 & 0xF in _VFP))
    return frozenset({_field(instruction, 16)} if moves_on else ())


def _by_an_operation(instruction: int) -> frozenset[int]:
    if instruction & 0x020000F0 == 0x90:
        if instruction & 0x01000000:
            return frozenset({_field(instruction, 12)})
        is_long = instruction & 0x00800000
        return frozenset({_field(instruction, 16), *([_field(instruction, 12)] if is_long else [])})
    if instruction & 0x03900090 == 0x01000080:
        is_long = instruction & 0x00600000 == 0x00400000
        return frozenset({_field(instruction, 16), *([_field(instruction, 12)] if is_long else [])})
    if instruction & 0x02000090 == 0x90:
        first = _field(instruction, 12)
        is_a_double = instruction & 0x00100060 == 0x40
        return frozenset({first, first + 1} if is_a_double else {first})
    keeps_flags = not instruction & 0x00100000
    if instruction >> 21 & 0xF in _COMPARISONS:
        gives_a_result = instruction & 0x0FF000F0 == 0x01600010 or (
            instruction & 0x0FBF0FFF == 0x010F0000 or instruction & 0x0FF00000 == 0x03000000
        )
        if not (keeps_flags and gives_a_result):
            return frozenset()
    return frozenset({_field(instruction, 12)})


def _by_two_moves_or_a_load(instruction: int) -> frozenset[int]:
    if instruction & 0x01E00000 != 0x00400000:
        return _floating_list(instruction)
    if instruction & 0x00100000:
        return frozenset({_field(instruction, 12), _field(instruction, 16)})
    return _floating(instruction, 0, 5, count=2)


def _by_floating_point(instruction: int) -> frozenset[int]:
    if instruction & 0x10:
        to_the_core = instruction & 0x00100000
        core = _field(instruction, 12)
        if to_the_core:
            return frozenset() if core == _PC else frozenset({core})
        return _floating(instruction, 16, 7) if not instruction & 0x00E00000 else frozenset()
    compares = instruction & 0x0FBE0E50 == 0x0EB40A40
    if compares:
        return frozenset()
    narrows = instruction & 0x0FBF0ED0 == 0x0EB70AC0
    to_a_whole_number = instruction & 0x0FBE0E50 == 0x0EBC0A40
    is_double = bool(instruction & 0x100)
    if narrows:
        is_double = not is_double
    if to_a_whole_number:
        is_double = False
    return _floating(instruction & ~0x100 | is_double << 8, 12, 22)


def _floating(instruction: int, at: int, low: int, count: int = 1) -> frozenset[int]:
    """The singles that a register field and its fifth bit name."""
    field, extra = _field(instruction, at), instruction >> low & 1
    if instruction & 0x100:
        first = 2 * (extra << 4 | field)
        return frozenset({FIRST_SINGLE + first, FIRST_SINGLE + first + 1})
    first = field << 1 | extra
    return frozenset(FIRST_SINGLE + first + index for index in range(count))


def _floating_list(instruction: int) -> frozenset[int]:
    """The singles that vldr, vstr, vldm and vstm move."""
    first = min(_floating(instruction, 12, 22))
    is_one = instruction & 0x01200000 == 0x01000000
    is_double = bool(instruction & 0x100)
    singles = 1 + is_double if is_one else instruction & (0xFE if is_double else 0xFF)
    return frozenset(range(first, first + singles))


def origins(
    code: Sequence[int], place: int, is_code: Callable[[int], bool] = lambda index: True
) -> frozenset[int]:
    """The instructions that may have given the registers that the store at place writes to
    memory what they hold. code is a function, by instructions, and is_code tells them from
    its constants."""
    before = _predecessors(code, is_code)
    found: set[int] = set()
    for register in stored(code[place]):
        found |= _definitions(code, place, register, before)
    return frozenset(found)


def _definitions(
    code: Sequence[int], place: int, register: int, before: Mapping[int, Sequence[int]]
) -> set[int]:
    found: set[int] = set()
    waiting, seen = deque(before[place]), {place}
    while waiting:
        index = waiting.popleft()
        if index in seen:
            continue
        seen.add(index)
        if register in written(code[index]):
            found.add(index)
            if code[index] >> 28 == _ALWAYS:
                continue
        waiting.extend(before[index])
    return found


def _predecessors(
    code: Sequence[int], is_code: Callable[[int], bool]
) -> Mapping[int, Sequence[int]]:
    """The instructions that each may come after."""
    before: dict[int, list[int]] = defaultdict(list)
    for index, instruction in enumerate(code):
        if not is_code(index):
            continue
        if arm.is_a_jump(instruction):
            target = arm.branch_target(index * arm.WORD_SIZE, instruction) // arm.WORD_SIZE
            if target < len(code):
                before[target].append(index)
        if not _never_goes_on(instruction):
            before[index + 1].append(index)
    return before


def _never_goes_on(instruction: int) -> bool:
    if instruction >> 28 != _ALWAYS:
        return False
    returns = instruction & 0x0FFFFFF0 == 0x012FFF10
    is_call = arm.is_a_call(instruction)
    return returns or arm.is_a_jump(instruction) or (not is_call and _PC in written(instruction))


def _field(instruction: int, at: int) -> int:
    return instruction >> at & 0xF
