import struct
import zlib

import pytest

from rc3ds.image import Image, Key
from rc3ds.relink import ISLAND_SIZE, Relink, RelinkError, Running
from tests.machine import HEAP, ISLANDS, ISLANDS_SIZE, Machine, game

ARENA = HEAP + 0x10000


class Game:
    """A game that runs, and the builds reloaded into it."""

    def __init__(self, name: str = "first") -> None:
        self.started = game(name)
        self.machine = Machine(self.started)
        self.running = Running()
        self.loaded = self.started
        self._arena = ARENA

    def relink(self, new: Image) -> Relink:
        return Relink(self.started, new, self.loaded, self.running)

    def reload(self, name: str, *reset: str) -> Relink:
        new = game(name)
        relink = self.relink(new)
        plan = relink.plan([key for key in new.by_key if str(key) in reset])
        linked = plan.link(self._arena, ISLANDS, ISLANDS_SIZE)
        self.machine.write(self._arena, linked.blob)
        self.machine.apply(linked.writes)
        self._arena += 0x1000
        self.running, self.loaded = linked.running, new
        return relink


def names(keys: object) -> list[str]:
    assert isinstance(keys, tuple | list)
    return [str(key) for key in keys]


def test_a_changed_function_runs_and_the_state_stays() -> None:
    playing = Game()
    playing.machine.call("start")
    playing.machine.call("frame")
    assert playing.machine.word("score") == 6

    playing.reload("second")
    assert playing.machine.word("score") == 6
    playing.machine.call("frame")

    assert playing.machine.word("score") == 6 + 3 * 3


def test_the_code_of_the_probe_stays_with_the_constants_only_it_uses() -> None:
    started, new = game("first"), game("second")
    probes = {item.address for item in new.items if str(item.key) in {"twice", "prize"}}

    relink = Relink(started, new, is_the_probes=probes.__contains__)
    plan = relink.plan()

    taken = {str(item.key) for item in [*plan.replaced, *plan.in_place, *plan.constants]}
    assert not {"twice", "prizes"} & {*names(relink.edited), *taken}
    assert "levels" in taken


def test_pointers_the_game_keeps_reach_the_new_function() -> None:
    playing = Game()
    playing.machine.call("start")
    callback = playing.machine.word("current")

    playing.reload("second")

    assert playing.machine.word("current") == callback
    assert playing.machine.call_at(callback, 5) == 15


def test_a_new_function_comes_with_its_variables_which_outlive_the_next_reload() -> None:
    playing = Game()
    playing.reload("second")
    playing.machine.call("take_extra")
    extra = playing.machine.word("current")
    assert playing.machine.call_at(extra, 1) == 1 + 8 + 1000
    assert playing.machine.call_at(extra, 2) == 2 + 9 + 100

    playing.reload("second")

    assert playing.machine.call_at(extra, 1) == 1 + 10 + 1000


def test_constants_change_in_place_or_move_when_they_grow() -> None:
    playing = Game()
    before = playing.machine.call("all_levels")

    playing.reload("second")

    assert [playing.machine.call("prize", index) for index in range(3)] == [10, 20, 30]
    levels = playing.machine.call("all_levels")
    assert levels != before
    assert struct.unpack("<5I", playing.machine.read(levels, 20)) == (5, 6, 7, 8, 9)
    assert playing.machine.call("last_level") == 9


def test_texts_come_with_the_functions_that_use_them() -> None:
    playing = Game()
    playing.reload("second")

    greeting = playing.machine.text_at(playing.machine.call("greeting"))

    assert greeting == "hello from the second game"


def test_going_back_leaves_the_code_and_constants_as_they_started() -> None:
    playing = Game()
    playing.reload("second")
    playing.reload("first")

    for segment in playing.started.segments:
        if not segment.writable:
            assert playing.machine.read(segment.address, len(segment.data)) == segment.data
    assert playing.machine.call("twice", 5) == 10


def test_one_build_after_another_never_mixes_them() -> None:
    playing = Game()
    for name, factor in [("second", 3), ("first", 2), ("second", 3), ("loop", 2)]:
        playing.reload(name)
        assert playing.machine.call("twice", 7) == 7 * factor


def test_new_code_calls_functions_far_from_it() -> None:
    playing = Game()
    playing.reload("loop")

    assert playing.machine.call("main") == 1008


def test_a_variable_with_a_new_initial_value_is_told_with_the_one_it_had() -> None:
    playing = Game()
    values = {str(value.key): value for value in playing.relink(game("second")).new_values}

    assert set(values) == {"speed", "lives", "title"}
    assert values["speed"].address == playing.machine.address("speed")
    assert values["speed"].initial == zlib.crc32(struct.pack("<I", 3))


def test_a_variable_set_anew_gets_the_builds_value_and_what_it_points_to() -> None:
    playing = Game()
    playing.reload("second", "speed", "title")

    assert playing.machine.word("speed") == 5
    assert playing.machine.word("lives") == 4
    assert playing.machine.text_at(playing.machine.word("title")) == "second"

    going_back = {str(value.key): value for value in playing.relink(game("first")).new_values}
    assert going_back["speed"].initial == zlib.crc32(struct.pack("<I", 5))
    assert going_back["title"].initial == zlib.crc32(
        playing.machine.read(playing.machine.address("title"), 4)
    )


def test_the_same_build_changes_nothing() -> None:
    playing = Game()
    relink = playing.relink(playing.started)

    assert not relink.plan()
    assert relink.edited == ()
    assert relink.new_values == ()


def test_what_was_edited_is_told_against_the_build_loaded_last() -> None:
    playing = Game()
    first = playing.reload("second")
    assert set(names(first.edited)) >= {"twice", "prizes", "levels", "greeting"}
    assert "extra" in names(first.added)
    assert "frame" not in names(first.edited)

    again = playing.relink(game("second"))

    assert again.edited == ()


def test_a_variable_that_changes_size_is_refused_by_name() -> None:
    with pytest.raises(RelinkError, match=r"score takes 8 bytes now and 4"):
        Game().reload("wider")


def test_more_functions_than_there_are_jumps_for_is_refused() -> None:
    playing = Game()
    plan = playing.relink(game("second")).plan()
    with pytest.raises(RelinkError, match="room to replace 2 functions"):
        plan.link(ARENA, ISLANDS, 2 * ISLAND_SIZE)


def test_the_code_in_memory_is_told_with_its_place_in_the_new_build() -> None:
    playing = Game()
    new = game("second")
    linked = playing.relink(new).plan().link(ARENA, ISLANDS, ISLANDS_SIZE)

    placed = {str(item.key): address for address, item in linked.code}

    twice = new.by_key[Key("twice")]
    offset = placed["twice"] - ARENA
    assert linked.blob[offset : offset + twice.size] == new.read_bytes(twice.address, twice.size)
