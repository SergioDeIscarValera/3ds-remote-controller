"""Hooks the functions of a running game, so that the probe hears when each is entered and
left.

The first instruction of a function becomes a jump to a stub, which calls the probe, puts
the address that this gives in place of the function's return address, runs the instruction
that the jump took the place of and goes on with the function. The jump goes through an
island beside the game's code when the stub lies further than a branch reaches.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rc3ds import arm
from rc3ds.image import Key
from rc3ds.protocol.messages import MemoryCopy
from rc3ds.relink import ISLAND_SIZE

_WORD = struct.Struct("<I")
_BEFORE = (
    0xE92D500F,  # push {r0-r3, ip, lr}
    0xE59F0020,  # ldr r0, number
    0xE1A0100E,  # mov r1, lr
    0xE28D2018,  # add r2, sp, #24
    0xE59FC018,  # ldr ip, enter
    0xE12FFF3C,  # blx ip
    0xE58D0014,  # str r0, [sp, #20]
    0xE8BD500F,  # pop {r0-r3, ip, lr}
)
_LITERAL = 5 * arm.WORD_SIZE
"""From the function's own instruction to the end of the stub."""
MOST_SIZE = (13 + 2 + 2) * arm.WORD_SIZE
"""How much one hook takes at most, outside its island."""


@dataclass(frozen=True, slots=True)
class Code:
    """A function where the running game has it."""

    key: Key
    address: int
    data: bytes


@dataclass(frozen=True, slots=True)
class Hooks:
    data: bytes
    """What goes to the address they were laid out for, before they are put in."""
    islands: bytes
    """What goes to the first free island and those after it."""
    hooked: tuple[Code, ...]
    """In the order of the numbers that the probe knows them by, from 1."""
    left_out: tuple[Key, ...]
    """Those that cannot be hooked, or that found no island left."""
    put_in: tuple[MemoryCopy, ...]
    take_out: tuple[MemoryCopy, ...]


def stub(code: Code, number: int, enter: int) -> bytes | None:
    """The code that runs before a function, wherever it lies; None for a function whose
    first instruction only works where it is, or that jumps back to it."""
    if len(code.data) < _WORD.size or _jumps_to_its_start(code):
        return None
    moved = arm.moved(_WORD.unpack_from(code.data)[0], code.address, code.data, _LITERAL)
    if moved is None:
        return None
    instruction, literal = moved
    after = code.address + _WORD.size
    return struct.pack("<13I", *_BEFORE, instruction, arm.JUMP, after, number, enter) + literal


def lay_out(
    functions: Iterable[Code], enter: int, address: int, islands: int, free_islands: int
) -> Hooks:
    """Hooks functions, with all it takes at address and the free islands, from islands on."""
    stubs, jumps, entries, starts = bytearray(), bytearray(), bytearray(), bytearray()
    hooked: list[Code] = []
    left_out: list[Key] = []
    for code in functions:
        own = stub(code, len(hooked) + 1, enter)
        at = address + len(stubs)
        far = not arm.reaches(code.address, at)
        if own is None or (far and len(jumps) == free_islands * ISLAND_SIZE):
            left_out.append(code.key)
            continue
        if far:
            island = islands + len(jumps)
            jumps += struct.pack("<II", arm.JUMP, at)
            at = island
        stubs += own
        entries += _WORD.pack(arm.branch(code.address, at))
        starts += code.data[: _WORD.size]
        hooked.append(code)
    entries_at = address + len(stubs)
    return Hooks(
        data=bytes(stubs + entries + starts),
        islands=bytes(jumps),
        hooked=tuple(hooked),
        left_out=tuple(left_out),
        put_in=_copies(hooked, entries_at),
        take_out=_copies(hooked, entries_at + len(entries)),
    )


def _copies(hooked: Sequence[Code], words: int) -> tuple[MemoryCopy, ...]:
    return tuple(
        MemoryCopy(target=code.address, source=words + index * _WORD.size, size=_WORD.size)
        for index, code in enumerate(hooked)
    )


def _jumps_to_its_start(code: Code) -> bool:
    """Each turn of a loop that starts with the function would look like another call."""
    return any(
        arm.is_a_jump(word)
        and arm.branch_target(code.address + index * _WORD.size, word) == code.address
        for index, (word,) in enumerate(_WORD.iter_unpack(code.data[: len(code.data) & ~3]))
    )
