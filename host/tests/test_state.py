import struct

import pytest

from rc3ds.protocol.messages import StateKind, StateReadResponse, StateValue
from rc3ds.state import State, StateError, describe, read, text_of, value_of


def float32(value: float) -> int:
    bits: int = struct.unpack("<I", struct.pack("<f", value))[0]
    return bits


def watched(kind: StateKind, number: int = 0, text: str = "", name: str = "value") -> StateValue:
    return StateValue(name, kind, number, text)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (watched(StateKind.I32, 5), 5),
        (watched(StateKind.I32, 0xFFFFFFFB), -5),
        (watched(StateKind.I32, 0x80000000), -(2**31)),
        (watched(StateKind.U32, 0xFFFFFFFB), 4_294_967_291),
        (watched(StateKind.BOOL, 1), True),
        (watched(StateKind.BOOL, 0), False),
        (watched(StateKind.TEXT, text="level 2"), "level 2"),
        (watched(StateKind.F32, float32(1.5)), 1.5),
        (watched(StateKind.F32, float32(0.1)), 0.1),
        (watched(StateKind.F32, float32(-3.4028234663852886e38)), -3.4028235e38),
        (watched(StateKind.F32, float32(float("inf"))), float("inf")),
    ],
)
def test_each_kind_reads_as_its_python_value(value: StateValue, expected: object) -> None:
    result = value_of(value)

    assert result == expected
    assert type(result) is type(expected)


def test_a_float_keeps_the_fewest_digits_that_are_still_the_same_float() -> None:
    for number in (0.1, 1 / 3, 16.7, 1e-7, 123456.789):
        shortest = value_of(watched(StateKind.F32, float32(number)))

        assert isinstance(shortest, float)
        assert float32(shortest) == float32(number)
        assert len(repr(shortest)) <= 11


def test_a_float_that_is_not_a_number_stays_one() -> None:
    result = value_of(watched(StateKind.F32, 0x7FC00001))

    assert isinstance(result, float)
    assert result != result


def test_a_reading_keeps_the_order_the_game_watched() -> None:
    response = StateReadResponse(
        frame=12,
        values=(
            watched(StateKind.U32, 3, name="lives"),
            watched(StateKind.TEXT, text="title", name="scene"),
        ),
    )

    state = read(response)

    assert state == State(12, {"lives": 3, "scene": "title"})
    assert list(state.values) == ["lives", "scene"]


@pytest.mark.parametrize(
    ("value", "text"),
    [(True, "true"), (False, "false"), (-3, "-3"), (1.5, "1.5"), ('say "hi"', '"say \\"hi\\""')],
)
def test_values_read_as_text(value: bool | int | float | str, text: str) -> None:
    assert text_of(value) == text


def test_the_description_names_the_frame_and_each_value() -> None:
    state = State(7, {"score": -3, "alive": True, "scene": "café"})

    assert describe(state) == 'frame 7\nscore = -3\nalive = true\nscene = "café"'
    assert describe(state, ["scene", "score"]) == 'frame 7\nscene = "café"\nscore = -3'


def test_a_game_that_watches_nothing_is_told_how_to() -> None:
    assert describe(State(0, {})) == "frame 0\nthe game watches no values: see rc3ds_game.h"


def test_a_name_the_game_does_not_watch_is_refused_with_those_it_does() -> None:
    state = State(1, {"score": 1, "lives": 3})

    with pytest.raises(StateError, match="does not watch a value named level; it watches score"):
        state.pick(["score", "level"])
    with pytest.raises(StateError, match="values named level, coins"):
        state.pick(["level", "coins"])
    with pytest.raises(StateError, match="watches no values, so not level"):
        State(1, {}).pick(["level"])
