import pytest

from rc3ds.input import KEY_TOUCH, InputSyntaxError, describe_steps, parse_step, parse_steps
from rc3ds.probe import INPUT_POLL_SECONDS, input_pause
from rc3ds.protocol.messages import InputStep

A, B, START, UP = 1, 2, 8, 64


@pytest.mark.parametrize(
    ("text", "step"),
    [
        ("a", InputStep(A, 0, 0, 0, 0, 1)),
        ("A+B:5", InputStep(A | B, 0, 0, 0, 0, 5)),
        ("start+up", InputStep(START | UP, 0, 0, 0, 0, 1)),
        ("wait:30", InputStep(0, 0, 0, 0, 0, 30)),
        ("touch=160,120:2", InputStep(KEY_TOUCH, 160, 120, 0, 0, 2)),
        ("touch=319,239", InputStep(KEY_TOUCH, 319, 239, 0, 0, 1)),
        ("circle=0,156:60", InputStep(0, 0, 0, 0, 156, 60)),
        ("a+circle=-156,-3", InputStep(A, 0, 0, -156, -3, 1)),
        ("zl+zr:65535", InputStep(1 << 14 | 1 << 15, 0, 0, 0, 0, 65535)),
    ],
)
def test_a_step_reads_as_its_buttons_positions_and_frames(text: str, step: InputStep) -> None:
    assert parse_step(text) == step


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a:0", "frames must be a whole number from 1 to 65535"),
        ("a:65536", "frames must be a whole number"),
        ("a:x", "frames must be a whole number"),
        ("a:\u0661", "frames must be a whole number"),
        ("touch=320,0", "outside 0..319, 0..239"),
        ("touch=0,-1", "outside 0..319, 0..239"),
        ("touch=1", "expected two whole numbers"),
        ("touch=a,b", "expected two whole numbers"),
        ("circle=157,0", "outside -156..156, -156..156"),
        ("jump", "'jump' is not wait, touch=X,Y, circle=X,Y or one of a, b"),
        ("pressure=3", "'pressure=3' is not wait"),
        ("a=1", "'a=1' is not wait"),
        ("a+", "'' is not wait"),
    ],
)
def test_a_step_that_cannot_be_read_says_why(text: str, message: str) -> None:
    with pytest.raises(InputSyntaxError, match=message):
        parse_step(text)


def test_at_most_512_steps_play_at_once() -> None:
    assert len(parse_steps(["a"] * 512)) == 512
    with pytest.raises(InputSyntaxError, match="at most 512 steps, not 513"):
        parse_steps(["a"] * 513)


def test_steps_and_frames_are_counted_in_the_singular_and_the_plural() -> None:
    assert describe_steps(parse_steps(["a"])) == "1 step, 1 frame"
    assert describe_steps(parse_steps(["a:3", "wait"])) == "2 steps, 4 frames"


def test_the_pause_between_looks_at_input_follows_the_frames_left() -> None:
    shortest, longest = INPUT_POLL_SECONDS

    assert input_pause(1) == shortest
    assert input_pause(4) == pytest.approx(3 / 60)
    assert input_pause(600) == longest
