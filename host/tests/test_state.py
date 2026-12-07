import struct

import pytest

from rc3ds.protocol.messages import StateKind, StateReadResponse, StateValue
from rc3ds.state import (
    Condition,
    ConditionSyntaxError,
    State,
    StateError,
    describe,
    parse_condition,
    read,
    text_of,
    value_of,
)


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


PLAYING = State(
    frame=90, values={"score": 120, "speed": 1.5, "lives": -1, "busy": False, "scene": "playing"}
)


@pytest.mark.parametrize(
    ("text", "condition"),
    [
        ("score >= 100", Condition("score", ">=", 100)),
        ("  speed<1.75 ", Condition("speed", "<", 1.75)),
        ("lives == -1", Condition("lives", "==", -1)),
        ("speed > 1e-3", Condition("speed", ">", 0.001)),
        ("busy != true", Condition("busy", "!=", True)),
        ('scene == "playing"', Condition("scene", "==", "playing")),
        ('scene != "a \\"quoted\\" é"', Condition("scene", "!=", 'a "quoted" é')),
        ("player.x-2_b <= 3", Condition("player.x-2_b", "<=", 3)),
    ],
)
def test_a_condition_reads_as_name_comparison_and_value(text: str, condition: Condition) -> None:
    parsed = parse_condition(text)

    assert parsed == condition
    assert type(parsed.expected) is type(condition.expected)


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("score", "is not NAME OP VALUE"),
        ("score = 3", "is not NAME OP VALUE"),
        ("a name == 3", "is not NAME OP VALUE"),
        ("score >= ", "not a number, true, false or a text"),
        ("scene == playing", "not a number, true, false or a text"),
        ('scene == "open', "not a number, true, false or a text"),
        ("score >= 1.", "not a number, true, false or a text"),
        ('scene < "b"', "orders text; use == or !="),
        ("busy > false", "orders true or false; use == or !="),
    ],
)
def test_a_condition_that_cannot_be_read_is_refused(text: str, complaint: str) -> None:
    with pytest.raises(ConditionSyntaxError, match=complaint):
        parse_condition(text)


@pytest.mark.parametrize(
    "text",
    [
        "score == 120",
        "score >= 120",
        "score > 119",
        "score != 7",
        "speed == 1.5",
        "speed < 2",
        "lives < 0",
        "busy == false",
        'scene == "playing"',
        'scene != "title"',
    ],
)
def test_a_condition_that_holds_gives_no_reason(text: str) -> None:
    assert parse_condition(text).check(PLAYING) is None


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("score > 120", "score > 120 does not hold: score is 120"),
        ('scene == "title"', 'scene == "title" does not hold: scene is "playing"'),
        ("busy == true", "busy == true does not hold: busy is false"),
        ("score == true", "score == true cannot hold: score is a number, 120"),
        ('busy == "no"', 'busy == "no" cannot hold: busy is true or false, false'),
        ("scene >= 3", 'scene >= 3 cannot hold: scene is text, "playing"'),
    ],
)
def test_a_condition_that_fails_says_what_the_value_was(text: str, reason: str) -> None:
    assert parse_condition(text).check(PLAYING) == reason


def test_a_condition_on_a_value_not_watched_names_those_that_are() -> None:
    with pytest.raises(StateError, match="does not watch a value named level; it watches score"):
        parse_condition("level == 2").check(PLAYING)
