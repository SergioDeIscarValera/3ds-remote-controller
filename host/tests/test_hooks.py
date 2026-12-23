import struct
from collections.abc import Iterable
from dataclasses import dataclass, field

import pytest

from rc3ds.calls import FIRST_MARK
from rc3ds.hooks import (
    MOST_MARK_SIZE,
    MOST_SIZE,
    Code,
    Hooks,
    Place,
    lay_out,
    mark_stub,
    stub,
    writing_places,
)
from rc3ds.image import Image, Key, Kind, Mode
from rc3ds.protocol.messages import MemoryCopy
from rc3ds.relink import ISLAND_SIZE
from tests.machine import HEAP, ISLANDS, Machine, game

STUBS = HEAP + 0x10000
ENTER = HEAP + 0x20000
LEAVE = HEAP + 0x20010
MARK = HEAP + 0x20020
CHANGES_ALL_IT_MAY = (
    0xE3A01001,  # mov r1, #1
    0xE3A02002,  # mov r2, #2
    0xE3A03003,  # mov r3, #3
    0xE3A0C00C,  # mov ip, #12
    0xE1510002,  # cmp r1, r2
    0xE12FFF1E,  # bx lr
)
FREE_ISLANDS = 500
LEFT = "left"


@dataclass
class Trace:
    """Stands for the probe: what it is called with, and what it does with the calls."""

    events: list[tuple[int, str]] = field(default_factory=list)
    calls: list[tuple[int, int, int]] = field(default_factory=list)

    def enter(self, number: int, back: int, stack: int, own_stack: int) -> tuple[int, int]:
        self.events.append((number, "entered"))
        self.calls.append((number, back, stack))
        return LEAVE, 0

    def leave(self, result: int, _r1: int, _r2: int, stack: int) -> tuple[int, int]:
        number, back, at_entry = self.calls.pop()
        assert stack == at_entry
        self.events.append((number, LEFT))
        return result, back


def codes(image: Image, *names: str) -> list[Code]:
    return [
        Code(item.key, item.address, image.read_bytes(item.address, item.size))
        for item in image.items
        if item.kind is Kind.FUNCTION and (not names or item.key.name in names)
    ]


def hook(machine: Machine, *names: str) -> tuple[Hooks, Trace]:
    trace = Trace()
    machine.answer(ENTER, trace.enter)
    machine.answer(LEAVE, trace.leave)
    hooks = lay_out(codes(machine.image, *names), ENTER, STUBS, ISLANDS, FREE_ISLANDS)
    machine.apply([(STUBS, hooks.data), (ISLANDS, hooks.islands)])
    patch(machine, hooks.put_in)
    return hooks, trace


def patch(machine: Machine, copies: Iterable[MemoryCopy]) -> None:
    machine.apply((copy.target, machine.read(copy.source, copy.size)) for copy in copies)


def play(machine: Machine) -> list[int]:
    machine.call("start")
    return [machine.call(name) for name in ("frame", "next_frame", "last_level", "frame")]


@pytest.mark.parametrize("name", ["first", "second", "wider", "loop"])
def test_a_hooked_game_does_what_it_did(name: str) -> None:
    plain, hooked = Machine(game(name)), Machine(game(name))
    hooks, trace = hook(hooked)

    assert play(hooked) == play(plain)
    assert not hooks.left_out
    for item in hooked.image.items:
        if item.kind is Kind.VARIABLE:
            assert hooked.read(item.address, item.size) == plain.read(item.address, item.size)
    assert not trace.calls
    assert trace.events.count((1, LEFT)) == trace.events.count((1, "entered"))


def test_the_trace_tells_who_called_whom() -> None:
    machine = Machine(game("first"))
    hooks, trace = hook(machine, "frame", "twice")
    machine.call("start")
    frame, twice = (
        1 + [str(code.key) for code in hooks.hooked].index(name) for name in ("frame", "twice")
    )
    trace.events.clear()

    machine.call("frame")

    assert trace.events[0] == (frame, "entered")
    assert trace.events[-1] == (frame, LEFT)
    assert (twice, "entered") in trace.events[1:-1]


def test_a_game_without_its_hooks_is_as_it_was() -> None:
    plain, hooked = Machine(game("first")), Machine(game("first"))
    hooks, trace = hook(hooked)

    patch(hooked, hooks.take_out)

    code = plain.image.code
    assert hooked.read(code.address, len(code.data)) == plain.read(code.address, len(code.data))
    play(hooked)
    assert not trace.events


def test_a_stub_near_the_function_needs_no_island() -> None:
    near = Code(Key("near"), STUBS + 0x1000, struct.pack("<II", 0xE3A00007, 0xE12FFF1E))

    hooks = lay_out([near], ENTER, STUBS, ISLANDS, 0)

    assert hooks.hooked == (near,)
    assert not hooks.islands


def test_functions_past_the_last_island_are_left_out() -> None:
    functions = codes(game("first"))

    hooks = lay_out(functions, ENTER, STUBS, ISLANDS, 2)

    assert list(hooks.hooked) == functions[:2]
    assert len(hooks.islands) == 2 * ISLAND_SIZE
    assert hooks.left_out == tuple(code.key for code in functions[2:])


def test_a_hook_takes_no_more_than_it_may() -> None:
    functions = codes(game("second"))

    hooks = lay_out(functions, ENTER, STUBS, ISLANDS, FREE_ISLANDS)

    assert len(hooks.data) <= MOST_SIZE * len(functions)


@pytest.mark.parametrize(
    ("words", "why"),
    [
        ((0xE2500001, 0x1AFFFFFD, 0xE12FFF1E), "its loop starts where it does"),
        ((0xEB000000, 0xE12FFF1E), "a call cannot move"),
        ((), "nothing is there"),
    ],
)
def test_some_functions_cannot_be_hooked(words: tuple[int, ...], why: str) -> None:
    code = Code(Key("f"), 0x00100000, struct.pack(f"<{len(words)}I", *words))

    assert stub(code, 1, ENTER) is None, why


def places_of(image: Image, *names: str) -> list[Place]:
    def places_in(code: Code) -> list[Place]:
        places, every = writing_places(
            code, lambda offset: image.mode_at(code.address + offset) is Mode.ARM
        )
        assert every
        return places

    return [place for code in codes(image, *names) for place in places_in(code)]


def mark(machine: Machine, *names: str) -> tuple[Hooks, list[tuple[int, int]]]:
    """Hooks and marks a game, and gives the list that the marks come to, each with the
    stack pointer that the probe finds."""
    seen: list[tuple[int, int]] = []

    def noted(number: int, _r1: int, _r2: int, stack: int) -> tuple[int, int]:
        seen.append((number, stack))
        return number, 0

    trace = Trace()
    machine.answer(ENTER, trace.enter)
    machine.answer(LEAVE, trace.leave)
    machine.answer(MARK + 4 * (len(CHANGES_ALL_IT_MAY) - 1), noted)
    hooks = lay_out(
        codes(machine.image, *names),
        ENTER,
        STUBS,
        ISLANDS,
        FREE_ISLANDS,
        places=places_of(machine.image, *names),
        mark=MARK,
    )
    probe = struct.pack(f"<{len(CHANGES_ALL_IT_MAY)}I", *CHANGES_ALL_IT_MAY)
    machine.apply([(STUBS, hooks.data), (ISLANDS, hooks.islands), (MARK, probe)])
    patch(machine, hooks.put_in)
    return hooks, seen


@pytest.mark.parametrize("name", ["first", "second", "wider", "loop"])
def test_a_marked_game_does_what_it_did(name: str) -> None:
    plain, marked = Machine(game(name)), Machine(game(name))
    hooks, seen = mark(marked)

    assert play(marked) == play(plain)
    assert seen
    assert not hooks.unmarked
    for item in marked.image.items:
        if item.kind is Kind.VARIABLE:
            assert marked.read(item.address, item.size) == plain.read(item.address, item.size)
    assert all(stack % 8 == 0 for _, stack in seen)


def test_the_marks_tell_which_places_the_game_came_by() -> None:
    machine = Machine(game("first"))
    hooks, seen = mark(machine, "frame")
    machine.call("start")
    seen.clear()

    machine.call("frame")

    came_by = [hooks.marked[number - FIRST_MARK] for number, _ in seen]
    assert came_by
    assert {str(place.code.key) for place in came_by} == {"frame"}
    assert came_by == sorted(came_by, key=lambda place: place.offset)


def test_marks_take_no_more_than_they_may() -> None:
    image = game("second")
    places = places_of(image)

    hooks = lay_out([], ENTER, STUBS, ISLANDS, FREE_ISLANDS, places=places, mark=MARK)

    assert len(hooks.data) <= MOST_MARK_SIZE * len(places)


def test_the_places_that_write_are_the_stores_and_the_calls() -> None:
    words = (
        0xE92D4010,  # push {r4, lr}, where the hook of the function stands
        0xE5900000,  # ldr r0, [r0]
        0xE5810000,  # str r0, [r1]
        0xEB000100,  # bl a function
        0xE5801000,  # a constant that looks like a store
    )
    code = Code(Key("f"), 0x00100000, struct.pack("<5I", *words))

    places, every = writing_places(code, lambda offset: offset < 16)

    assert [place.offset for place in places] == [8, 12]
    assert every


def test_nothing_comes_between_a_reservation_and_its_store() -> None:
    words = (
        0xE1A00000,  # nop
        0xE1923F9F,  # ldrex r3, [r2]
        0xE5803000,  # str r3, [r0]
        0xE1821F93,  # strex r1, r3, [r2]
        0xE5813000,  # str r3, [r1]
    )
    code = Code(Key("f"), 0x00100000, struct.pack("<5I", *words))

    places, every = writing_places(code, lambda offset: True)

    assert [place.offset for place in places] == [16]
    assert not every


@pytest.mark.parametrize(
    "instruction", [0xFA000000, 0xE12FFF3E], ids=["a call of Thumb code", "a call through lr"]
)
def test_some_calls_cannot_be_marked(instruction: int) -> None:
    code = Code(Key("f"), 0x00100000, struct.pack("<2I", 0xE1A00000, instruction))
    place = Place(code, 4)

    hooks = lay_out([], ENTER, STUBS, ISLANDS, FREE_ISLANDS, places=[place], mark=MARK)

    assert mark_stub(place, FIRST_MARK, MARK) is None
    assert hooks.unmarked == (place,)
    assert not hooks.put_in
