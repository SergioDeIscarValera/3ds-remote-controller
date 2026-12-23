"""Where a game can stop, where it goes from there, and where it may have come from."""

from __future__ import annotations

import itertools
import struct
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from pathlib import Path

from rc3ds import arm, ownership, steps
from rc3ds.dwarf import Dwarf
from rc3ds.hooks import Code, Place, places_of, stop_stub
from rc3ds.image import Image, Kind, Mode, Segment

_NOT_ENTERED = {"aptMainLoop"}


class DebuggerError(Exception):
    """The game cannot be debugged, or not taken to where it was; the message says why."""


class Program:
    """The code of a build, and where the game that runs it can stop."""

    def __init__(self, image: Image, dwarf: Dwarf) -> None:
        self._image = image
        self._is_the_probes = ownership.is_the_probes(dwarf)
        self._places: dict[int, dict[int, Place]] = {}

    @property
    def path(self) -> Path:
        return self._image.path

    @property
    def code(self) -> Segment:
        return self._image.code

    def jumps_out(self, running: bytes) -> list[int]:
        """The addresses where the code that runs, which a game has instead of its own, leaves
        it with a jump that the build has not."""
        code = self.code
        pairs = zip(
            struct.iter_unpack("<I", code.data), struct.iter_unpack("<I", running), strict=True
        )
        found = []
        for at, ((own,), (now,)) in zip(
            itertools.count(code.address, arm.WORD_SIZE), pairs, strict=False
        ):
            if now != own and arm.is_a_jump(now):
                target = arm.branch_target(at, now)
                if not code.address <= target < code.address + len(code.data):
                    found.append(at)
        return found

    def function_at(self, address: int) -> Code | None:
        item = self._image.item_at(address)
        if item is None or item.kind is not Kind.FUNCTION:
            return None
        return Code(item.key, item.address, self._image.read_bytes(item.address, item.size))

    def place_at(self, address: int) -> Place | None:
        """The instruction at an address, if the game can stop before it. Neither can it in
        the probe, nor between ldrex and strex, nor in Thumb code."""
        code = self.function_at(address)
        if code is None:
            return None
        if code.address not in self._places:
            self._places[code.address] = dict(self._places_in(code))
        return self._places[code.address].get(address)

    def can_stop_at(self, address: int) -> bool:
        return self.place_at(address) is not None

    def stop_at(self, address: int) -> Place:
        place = self.place_at(address)
        if place is None:
            raise DebuggerError(f"the game cannot stop at {address:#010x}")
        return place

    def instruction_at(self, address: int) -> int:
        word = self._image.word(address)
        if word is None:
            raise DebuggerError(f"the game has no code at {address:#010x}")
        return word

    def _places_in(self, code: Code) -> Iterator[tuple[int, Place]]:
        if not self._enters(code):
            return
        for place, may_stop in places_of(code, lambda offset: self._is_arm(code.address + offset)):
            if may_stop and stop_stub(place, 1, 0) is not None:
                yield place.address, place

    def _enters(self, code: Code) -> bool:
        return code.key.name not in _NOT_ENTERED and not self._is_the_probes(code.address)

    def _is_arm(self, address: int) -> bool:
        return self._image.mode_at(address) is Mode.ARM

    @cached_property
    def _branches(self) -> Mapping[int, Sequence[int]]:
        """The branches to each address, but for calls."""
        found = defaultdict(list)
        code = self._image.code
        words = struct.iter_unpack("<I", code.data[: len(code.data) & -arm.WORD_SIZE])
        for index, (word,) in enumerate(words):
            if arm.is_a_jump(word):
                at = code.address + index * arm.WORD_SIZE
                found[arm.branch_target(at, word)].append(at)
        return found

    def before(self, address: int, caller: int) -> set[int]:
        """The instructions that the game can stop at and that it may have come from to the one
        at an address: the last of them that it came by is the one. caller is the value of lr
        there."""
        found: set[int] = set()
        seen, ahead = {address}, self._right_before(address, caller)
        while ahead:
            at = ahead.pop()
            if at in seen:
                continue
            seen.add(at)
            if self.place_at(at) is not None:
                found.add(at)
            elif self.function_at(at) is not None:
                ahead |= self._right_before(at, caller)
        return found

    def _right_before(self, address: int, caller: int) -> set[int]:
        found = set(self._branches.get(address, ()))
        code = self.function_at(address)
        if code is None:
            return found
        if address == code.address:
            return found | {caller - arm.WORD_SIZE}
        found |= {at for at in self._instructions(code) if self._jumps_anywhere(at)}
        previous = address - arm.WORD_SIZE
        if self._is_arm(previous) and steps.goes_on(self.instruction_at(previous)):
            found |= {previous, *self._returns_to(address)}
        return found

    def stops_before(self, address: int) -> set[int]:
        """The instruction at an address, or those before it that the game can stop at."""
        return {address} if self.can_stop_at(address) else self.before(address, 0)

    def is_only_before(self, address: int, there: int) -> bool:
        """Whether the game always goes from there to an address, and comes from nowhere else."""
        return (
            there == address - arm.WORD_SIZE
            and self._right_before(address, 0) == {there}
            and not self._decides(there)
            and not arm.is_a_branch(self.instruction_at(there))
        )

    def _instructions(self, code: Code) -> Iterator[int]:
        for address in range(code.address, code.address + len(code.data) & -4, arm.WORD_SIZE):
            if self._is_arm(address):
                yield address

    def _goes_anywhere(self, address: int) -> bool:
        there = self.instruction_at(address)
        return steps.goes_anywhere(there) and not arm.is_a_call(there)

    def _jumps_anywhere(self, address: int) -> bool:
        return self._goes_anywhere(address) and not steps.is_a_return(self.instruction_at(address))

    def _returns_to(self, address: int) -> Iterator[int]:
        """The ends of the function that is called right before an address."""
        call = self.instruction_at(address - arm.WORD_SIZE)
        if not (arm.is_a_call(call) and arm.is_a_branch(call)):
            return
        yield from self.ends_of(arm.branch_target(address - arm.WORD_SIZE, call))

    def ends_of(self, function: int) -> Iterator[int]:
        """Where a function returns, or one that it leaves the return to; none if it is not
        one that the game can stop in."""
        ahead, seen = [function], set()
        while ahead:
            code = self.function_at(ahead.pop())
            if code is None or code.address in seen or not self._enters(code):
                continue
            seen.add(code.address)
            for at in self._instructions(code):
                there = self.instruction_at(at)
                if self._goes_anywhere(at):
                    yield at
                elif arm.is_a_jump(there):
                    target = arm.branch_target(at, there)
                    if not code.address <= target < code.address + len(code.data):
                        yield at
                        ahead.append(target)

    def leads_out(self, start: int, end: int) -> set[int]:
        """Where the game may stop once it leaves a stretch of code: the addresses outside that
        it may go to, and the instructions inside that alone know where they go."""
        found = set()
        for at in range(start, end, arm.WORD_SIZE):
            if not self._is_arm(at):
                continue
            there = self.instruction_at(at)
            if arm.is_a_call(there) or steps.goes_anywhere(there):
                found.add(at)
            elif arm.is_a_branch(there):
                found.add(arm.branch_target(at, there))
            if steps.goes_on(there):
                found.add(at + arm.WORD_SIZE)
        return {at for at in found if not start <= at < end or self._decides(at)}

    def first_stops(self, addresses: Iterable[int], back: int) -> set[int]:
        """The first instructions that the game can stop at from any of the addresses on. back
        is where it goes from a function that it cannot stop in."""
        found, seen, ahead = set(), set(), {*addresses}
        while ahead:
            at = ahead.pop()
            if at in seen:
                continue
            seen.add(at)
            code = self.function_at(at)
            if self.can_stop_at(at):
                found.add(at)
            elif code is None or not self._enters(code) or not self._is_arm(at):
                ahead.add(back)
            else:
                ahead |= self._right_after(at, back)
        return found

    def right_after(self, address: int) -> set[int]:
        """The first instructions that the game can stop at once it ran the one at an address, a
        call counted as one. None is known after a jump to elsewhere."""
        if not steps.goes_on(self.instruction_at(address)):
            return set()
        return self.first_stops([address + arm.WORD_SIZE], address)

    def _right_after(self, address: int, back: int) -> set[int]:
        there = self.instruction_at(address)
        found = {address + arm.WORD_SIZE} if steps.goes_on(there) else set()
        if arm.is_a_jump(there):
            found.add(arm.branch_target(address, there))
        return found | {back} if self._goes_anywhere(address) else found

    def _decides(self, address: int) -> bool:
        there = self.instruction_at(address)
        return arm.is_a_call(there) or steps.goes_anywhere(there)
