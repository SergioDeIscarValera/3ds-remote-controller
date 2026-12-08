"""Input steps for a game that links the probe, and the text form the command line takes.

A step is "PART+PART...[:FRAMES]". A part is a button, "wait" for no button,
"touch=X,Y" for the bottom screen or "circle=X,Y" for the circle pad. FRAMES
counts the game's calls to hidScanInput and defaults to 1. Buttons missing
from the next step are released, so pressing one twice needs a wait between.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from rc3ds.protocol.messages import InputStep

BUTTONS = {
    "a": 1 << 0,
    "b": 1 << 1,
    "select": 1 << 2,
    "start": 1 << 3,
    "right": 1 << 4,
    "left": 1 << 5,
    "up": 1 << 6,
    "down": 1 << 7,
    "r": 1 << 8,
    "l": 1 << 9,
    "x": 1 << 10,
    "y": 1 << 11,
    "zl": 1 << 14,
    "zr": 1 << 15,
}
KEY_TOUCH = 1 << 20
TOUCH_WIDTH = 320
TOUCH_HEIGHT = 240
CIRCLE_RADIUS = 156
MAX_FRAMES = 0xFFFF
MAX_STEPS = 512


class InputSyntaxError(ValueError):
    """A step that cannot be read."""


def describe_steps(steps: Sequence[InputStep]) -> str:
    """How many steps and frames, such as "1 step, 3 frames"."""
    return f"{_count(len(steps), 'step')}, {_count(sum(step.frames for step in steps), 'frame')}"


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}" if number == 1 else f"{number} {thing}s"


def parse_steps(texts: Iterable[str]) -> list[InputStep]:
    steps = [parse_step(text) for text in texts]
    if len(steps) > MAX_STEPS:
        raise InputSyntaxError(f"at most {MAX_STEPS} steps, not {len(steps)}")
    return steps


def parse_step(text: str) -> InputStep:
    parts, _, frames_text = text.lower().partition(":")
    frames = _frames(frames_text, text) if frames_text else 1
    keys = touch_x = touch_y = circle_x = circle_y = 0
    for part in parts.split("+"):
        name, equals, value = part.partition("=")
        if equals and name == "touch":
            touch_x, touch_y = _pair(value, text, range(TOUCH_WIDTH), range(TOUCH_HEIGHT))
            keys |= KEY_TOUCH
        elif equals and name == "circle":
            reach = range(-CIRCLE_RADIUS, CIRCLE_RADIUS + 1)
            circle_x, circle_y = _pair(value, text, reach, reach)
        elif not equals and name in BUTTONS:
            keys |= BUTTONS[name]
        elif part != "wait":
            known = ", ".join(BUTTONS)
            raise InputSyntaxError(
                f"{text!r}: {part!r} is not wait, touch=X,Y, circle=X,Y or one of {known}"
            )
    return InputStep(keys, touch_x, touch_y, circle_x, circle_y, frames)


def _frames(text: str, step: str) -> int:
    if not (text.isascii() and text.isdecimal()) or not 1 <= int(text) <= MAX_FRAMES:
        raise InputSyntaxError(f"{step!r}: frames must be a whole number from 1 to {MAX_FRAMES}")
    return int(text)


def _pair(text: str, step: str, first: range, second: range) -> tuple[int, int]:
    numbers = text.split(",")
    try:
        x, y = (int(number) for number in numbers)
    except ValueError:
        raise InputSyntaxError(f"{step!r}: expected two whole numbers, like 160,120") from None
    if x not in first or y not in second:
        raise InputSyntaxError(
            f"{step!r}: {x},{y} is outside {first.start}..{first.stop - 1}, "
            f"{second.start}..{second.stop - 1}"
        )
    return x, y
