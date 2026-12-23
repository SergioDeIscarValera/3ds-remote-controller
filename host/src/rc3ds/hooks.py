"""Hooks the functions of a running game, so that the probe hears when each is entered and
left.

The first instruction of a function becomes a jump to a stub, which calls the probe, puts
the address that this gives in place of the function's return address, runs the instruction
that the jump took the place of and goes on with the function. The jump goes through an
island beside the game's code when the stub lies further than a branch reaches.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass

from rc3ds import arm
from rc3ds.calls import FIRST_MARK
from rc3ds.image import Key
from rc3ds.protocol.messages import MemoryCopy
from rc3ds.relink import ISLAND_SIZE

_WORD = struct.Struct("<I")
_NOTHING = 0xE1A00000
"""mov r0, r0"""
_MARKS = (
    0xE92D500F,  # push {r0-r3, ip, lr}
    0xE10F1000,  # mrs r1, cpsr
    0xE59F0030,  # ldr r0, number
    0xE1A0200D,  # mov r2, sp
    0xE3CDD007,  # bic sp, sp, #7
    0xE92D0006,  # push {r1, r2}
    0xE59FC024,  # ldr ip, mark
    0xE12FFF3C,  # blx ip
    0xE8BD0006,  # pop {r1, r2}
    0xE1A0D002,  # mov sp, r2
    0xE12CF001,  # msr cpsr_fs, r1
    0xE8BD500F,  # pop {r0-r3, ip, lr}
)
_WAY_BACK = 3 * arm.WORD_SIZE
"""From the first of the two instructions that a mark stands before to where they go on."""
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
_STOPS = (
    0xE92D4001,  # push {r0, lr}
    0xE59F0018,  # ldr r0, number
    0xE59FE018,  # ldr lr, here
    0xE12FFF3E,  # blx lr
    0xE8BD4001,  # pop {r0, lr}
)
_LITERAL = 5 * arm.WORD_SIZE
"""From the function's own instruction to the end of the stub."""
MOST_SIZE = (13 + 2 + 2) * arm.WORD_SIZE
"""How much one hook takes at most, outside its island."""
MOST_MARK_SIZE = (18 + 1 + 2) * arm.WORD_SIZE
"""How much one mark takes at most, outside its island."""
MOST_STOP_SIZE = (11 + 8) * arm.WORD_SIZE
"""How much one stop takes at most, outside its island."""


@dataclass(frozen=True, slots=True)
class Code:
    """A function where the running game has it."""

    key: Key
    address: int
    data: bytes

    def __contains__(self, address: int) -> bool:
        return self.address <= address < self.address + len(self.data)


@dataclass(frozen=True, slots=True)
class Place:
    """An instruction of a function where the running game has it, to be marked."""

    code: Code
    offset: int

    @property
    def address(self) -> int:
        return self.code.address + self.offset

    @property
    def instruction(self) -> int:
        word: int = _WORD.unpack_from(self.code.data, self.offset)[0]
        return word


def places_of(code: Code, is_code: Callable[[int], bool]) -> Iterator[tuple[Place, bool]]:
    """The instructions of a function, and whether something may come before each: between
    ldrex and strex nothing may. is_code tells them from the constants beside them, by
    offset."""
    reserved = False
    for offset in range(0, len(code.data) & -_WORD.size, _WORD.size):
        if is_code(offset):
            place = Place(code, offset)
            gives_up = arm.gives_up_a_reservation(place.instruction)
            yield place, not (reserved or gives_up)
            reserved = (reserved or arm.reserves(place.instruction)) and not gives_up


def writing_places(code: Code, is_code: Callable[[int], bool]) -> tuple[list[Place], bool]:
    """The places of a function where it may write to memory: its stores, and its calls of
    others. False with them when it has one that must not be marked. The first instruction is
    not among them, as the hook of the function stands there."""
    writing = [
        (place, may_be_marked)
        for place, may_be_marked in places_of(code, is_code)
        if arm.is_a_store(place.instruction) or arm.is_a_call(place.instruction)
    ]
    places = [place for place, may_be_marked in writing if may_be_marked and place.offset > 0]
    return places, all(may_be_marked for _, may_be_marked in writing)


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
    marked: tuple[Place, ...]
    """In the order of the numbers of their marks, from the first mark on."""
    unmarked: tuple[Place, ...]
    """Those that cannot be marked, or that found no island left."""
    put_in: tuple[MemoryCopy, ...]
    take_out: tuple[MemoryCopy, ...]

    @property
    def instructions(self) -> dict[int, int]:
        """The game's own at the addresses where jumps are put in."""
        firsts = {code.address: _WORD.unpack_from(code.data)[0] for code in self.hooked}
        return firsts | {place.address: place.instruction for place in self.marked}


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


@dataclass(frozen=True, slots=True)
class Stops:
    """Jumps to where the game may stop, laid out like Hooks."""

    data: bytes
    islands: bytes
    places: tuple[Place, ...]
    """In the order of their numbers, from 1."""
    stubs: tuple[range, ...]
    """The addresses of the code that runs at each of them."""
    put_in: tuple[MemoryCopy, ...]
    take_out: tuple[MemoryCopy, ...]

    def stands_for(self, address: int) -> int:
        """The place whose code lies at an address, or the address itself."""
        there = (
            place for place, stub in zip(self.places, self.stubs, strict=True) if address in stub
        )
        return next((place.address for place in there), address)


def mark_stub(place: Place, number: int, mark: int) -> bytes | None:
    """The code that notes a mark and then does what the instruction at the place does; None
    when that one only works where it is."""
    return _before(place, _MARKS, number, mark)


def stop_stub(place: Place, number: int, here: int) -> bytes | None:
    """The code that asks the probe whether to stop before the instruction at the place; None
    when that one only works where it is."""
    there = place.instruction
    jump = arm.moved_table_jump(there, place.address)
    if jump is None:
        return _before(place, _STOPS, number, here)
    to_the_jump = arm.branch(0, 5 * _WORD.size) & 0x0FFFFFFF | there & 0xF0000000
    after = place.address + _WORD.size
    words = (*_STOPS, _NOTHING, to_the_jump, arm.JUMP, after, number, here)
    return struct.pack(f"<{len(words)}I", *words) + jump


def _before(place: Place, code: Sequence[int], number: int, function: int) -> bytes | None:
    """Code of the probe's, which finds a number and a function 16 and 20 bytes after its end,
    and then the instruction at the place."""
    there = place.instruction
    if arm.is_a_call(there):
        call = arm.moved_call(there, place.address, _WAY_BACK, _LITERAL)
        if call is None:
            return None
        first, second, literal = call
    else:
        moved = arm.moved(there, place.address, place.code.data[place.offset :], _LITERAL)
        if moved is None:
            return None
        first, (second, literal) = _NOTHING, moved
    after = place.address + _WORD.size
    words = (*code, first, second, arm.JUMP, after, number, function)
    return struct.pack(f"<{len(words)}I", *words) + literal


class _Layout:
    """Puts one stub after another, and makes the jumps to them."""

    def __init__(self, address: int, islands: int, free_islands: int) -> None:
        self._address = address
        self._islands = islands
        self._room = free_islands * ISLAND_SIZE
        self._stubs, self._jumps = bytearray(), bytearray()
        self._entries, self._before = bytearray(), bytearray()
        self._targets: list[int] = []
        self.stubs: list[range] = []

    def add(self, target: int, before: int, own: bytes | None) -> bool:
        """Has the game run its own stub instead of the instruction at target, if it can."""
        start = at = self._address + len(self._stubs)
        far = not arm.reaches(target, at)
        if own is None or (far and len(self._jumps) == self._room):
            return False
        if far:
            island = self._islands + len(self._jumps)
            self._jumps += struct.pack("<II", arm.JUMP, at)
            at = island
        self._stubs += own
        self.stubs.append(range(start, start + len(own)))
        self._entries += _WORD.pack(arm.branch(target, at))
        self._before += _WORD.pack(before)
        self._targets.append(target)
        return True

    @property
    def data(self) -> bytes:
        return bytes(self._stubs + self._entries + self._before)

    @property
    def islands(self) -> bytes:
        return bytes(self._jumps)

    @property
    def put_in(self) -> tuple[MemoryCopy, ...]:
        return self._copies(self._address + len(self._stubs))

    @property
    def take_out(self) -> tuple[MemoryCopy, ...]:
        return self._copies(self._address + len(self._stubs) + len(self._entries))

    def _copies(self, words: int) -> tuple[MemoryCopy, ...]:
        return tuple(
            MemoryCopy(target=target, source=words + index * _WORD.size, size=_WORD.size)
            for index, target in enumerate(self._targets)
        )


def lay_out(
    functions: Iterable[Code],
    enter: int,
    address: int,
    islands: int,
    free_islands: int,
    *,
    places: Iterable[Place] = (),
    mark: int = 0,
) -> Hooks:
    """Hooks functions and marks places, with all it takes at address and the free islands,
    from islands on."""
    layout = _Layout(address, islands, free_islands)
    hooked: list[Code] = []
    left_out: list[Key] = []
    for code in functions:
        own = stub(code, len(hooked) + 1, enter)
        if own is not None and layout.add(code.address, _WORD.unpack_from(code.data)[0], own):
            hooked.append(code)
        else:
            left_out.append(code.key)
    marked: list[Place] = []
    unmarked: list[Place] = []
    for place in places:
        own = mark_stub(place, FIRST_MARK + len(marked), mark)
        added = layout.add(place.address, place.instruction, own)
        (marked if added else unmarked).append(place)
    return Hooks(
        data=layout.data,
        islands=layout.islands,
        hooked=tuple(hooked),
        left_out=tuple(left_out),
        marked=tuple(marked),
        unmarked=tuple(unmarked),
        put_in=layout.put_in,
        take_out=layout.take_out,
    )


def lay_out_stops(
    places: Iterable[Place], here: int, address: int, islands: int, free_islands: int
) -> Stops:
    """Has the game call the code at here before each of the places. All must be ones that a
    jump may take the place of."""
    layout = _Layout(address, islands, free_islands)
    stopped = tuple(places)
    for number, place in enumerate(stopped, 1):
        if not layout.add(place.address, place.instruction, stop_stub(place, number, here)):
            raise ValueError(f"the game cannot stop at {place.address:#010x}")
    return Stops(
        data=layout.data,
        islands=layout.islands,
        places=stopped,
        stubs=tuple(layout.stubs),
        put_in=layout.put_in,
        take_out=layout.take_out,
    )


def _jumps_to_its_start(code: Code) -> bool:
    """Each turn of a loop that starts with the function would look like another call."""
    return any(
        arm.is_a_jump(word)
        and arm.branch_target(code.address + index * _WORD.size, word) == code.address
        for index, (word,) in enumerate(_WORD.iter_unpack(code.data[: len(code.data) & ~3]))
    )
