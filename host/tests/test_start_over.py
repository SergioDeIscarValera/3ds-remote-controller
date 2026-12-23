"""A game that starts over in its process: its own variables as at first, its code new."""

import pytest

from rc3ds import ownership
from rc3ds.arena import stage_start
from rc3ds.dwarf import Dwarf
from rc3ds.image import Image
from rc3ds.protocol.messages import LiveInfoResponse
from rc3ds.relink import Own, Relink, RelinkError, Running
from tests.machine import HEAP, ISLANDS, ISLANDS_SIZE, Machine, game

ARENA = HEAP + 0x10000
INFO = LiveInfoResponse(
    run=1,
    islands=ISLANDS,
    islands_size=ISLANDS_SIZE,
    reserved=0,
    loop=0,
    stack=0,
    stack_size=0,
    starts=1,
)


class Game:
    """A game that runs in a machine, as a console starts it and a host starts it over."""

    def __init__(self, name: str) -> None:
        self.started = self.loaded = game(name)
        self.machine = Machine(self.started)
        self.running = Running()
        self.bytes_sent = 0
        self._arena = ARENA
        for constructor in self.started.constructors:
            self.machine.call_at(constructor)

    def start_over(self, name: str) -> None:
        new = game(name)
        own = ownership.of(new, Dwarf.read(new.path))
        relink = Relink(self.started, new, self.loaded, self.running, own)
        staged = stage_start(relink.plan(), self._arena, INFO)
        self.machine.write(self._arena, staged.data)
        self.machine.apply(
            (
                copy.target,
                self.machine.read(copy.source, copy.size) if copy.source else bytes(copy.size),
            )
            for copy in staged.copies
        )
        for constructor in staged.linked.constructors:
            self.machine.call_at(constructor)
        self.bytes_sent = len(staged.data)
        self._arena += 0x1000
        self.running, self.loaded = staged.linked.running, new

    def write_over(self, address: int) -> None:
        self._arena = address

    def reload(self, name: str) -> None:
        new = game(name)
        linked = (
            Relink(self.started, new, self.loaded, self.running)
            .plan()
            .link(self._arena, ISLANDS, ISLANDS_SIZE)
        )
        self.machine.write(self._arena, linked.blob)
        self.machine.apply(linked.writes)
        self._arena += 0x1000
        self.running, self.loaded = linked.running, new


def test_every_variable_of_the_game_is_as_at_first() -> None:
    playing = Game("first")
    playing.machine.call("start")
    playing.machine.call("frame")
    assert playing.machine.word("score") != 0

    playing.start_over("first")

    machine, fresh = playing.machine, Machine(playing.started)
    for item in playing.started.items:
        assert machine.read(item.address, item.size) == fresh.read(item.address, item.size), item


def test_variables_take_the_first_value_of_the_new_build() -> None:
    playing = Game("first")
    playing.machine.call("start")
    playing.machine.call("frame")

    playing.start_over("second")

    machine = playing.machine
    assert (machine.word("score"), machine.word("speed"), machine.word("lives")) == (0, 5, 9)
    assert machine.text_at(machine.word("title")) == "second"
    assert machine.call("twice", 7) == 21


def test_globals_are_constructed_again_and_new_ones_too() -> None:
    playing = Game("objects")
    assert playing.machine.call("strength") == 5

    playing.start_over("objects_changed")

    assert playing.machine.call("strength") == 9 + 3
    assert playing.machine.word("constructions") == 2


def test_a_static_local_is_constructed_again_on_its_first_use() -> None:
    playing = Game("objects")
    assert playing.machine.call("spawn", 2) == 2
    assert playing.machine.call("spawn", 3) == 2

    playing.start_over("objects")

    assert playing.machine.call("spawn", 3) == 3


def test_a_variable_may_change_its_size() -> None:
    playing = Game("objects")
    playing.machine.call("take_place", 0)

    playing.start_over("objects_changed")

    machine = playing.machine
    assert machine.call("last_place") == 5
    assert [machine.call("take_place", index) for index in (0, 5, 5)] == [2, 1, 2]
    assert machine.word("score") == 100


def test_what_moved_stays_where_it_is_on_a_later_reload_and_start() -> None:
    playing = Game("objects")
    playing.start_over("objects_changed")
    playing.machine.call("take_place", 5)

    playing.reload("objects_changed")
    assert playing.machine.call("place", 5) == 1

    playing.start_over("objects_changed")
    assert playing.machine.call("place", 5) == 0
    playing.start_over("objects")
    assert playing.machine.call("place", 0) == 1
    assert playing.machine.call("strength") == 5


def test_a_start_over_may_write_over_what_earlier_ones_put() -> None:
    playing = Game("objects")
    playing.start_over("objects_changed")
    playing.write_over(min(home.address for home in playing.running.variables.values()))

    playing.start_over("objects_changed")

    machine = playing.machine
    assert machine.call("last_place") == 5
    assert [machine.call("take_place", index) for index in (0, 5, 5)] == [2, 1, 2]
    assert machine.call("strength") == 9 + 3


def test_a_variable_that_moved_goes_home_when_it_fits_again() -> None:
    playing = Game("objects")
    playing.start_over("objects_changed")
    assert playing.running.variables

    playing.start_over("objects")

    assert not playing.running.variables


def test_a_reload_still_refuses_a_new_global_with_a_constructor() -> None:
    playing = Game("objects")
    with pytest.raises(RelinkError):
        playing.reload("objects_changed")


def test_a_method_edited_in_its_class_changes_the_functions_it_is_part_of() -> None:
    playing = Game("objects")
    assert not any(
        "Hero" in item.key.name and "blow" in item.key.name for item in game("objects").items
    )
    assert playing.machine.call("blow") == 5 * 2

    playing.reload("objects_edited")

    assert playing.machine.call("blow") == 5 * 3


def test_zeros_are_cleared_and_not_sent() -> None:
    playing = Game("first")
    playing.start_over("first")
    variables = sum(
        item.size for item in playing.started.items if item.key in own(playing.started).variables
    )
    assert variables > 0
    assert playing.bytes_sent < 200


def own(image: Image) -> Own:
    return ownership.of(image, Dwarf.read(image.path))


def test_the_constructors_of_a_c_game_are_its_own_only() -> None:
    assert own(game("first")).constructors == ()
    assert [str(item.key) for item in own(game("objects")).constructors] == [
        "_GLOBAL__sub_I_registered"
    ]
