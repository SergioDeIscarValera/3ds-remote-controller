import struct
from collections.abc import Iterable
from dataclasses import dataclass, field

import pytest

from rc3ds.hooks import MOST_SIZE, Code, Hooks, lay_out, stub
from rc3ds.image import Image, Key, Kind
from rc3ds.protocol.messages import MemoryCopy
from rc3ds.relink import ISLAND_SIZE
from tests.machine import HEAP, ISLANDS, Machine, game

STUBS = HEAP + 0x10000
ENTER = HEAP + 0x20000
LEAVE = HEAP + 0x20010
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
