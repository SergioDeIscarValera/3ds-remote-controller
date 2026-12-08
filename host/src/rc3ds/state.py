"""The values a game watches through rc3ds_game.h, as the host reads them."""

from __future__ import annotations

import json
import operator
import re
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from rc3ds.protocol.messages import StateKind, StateReadResponse, StateValue

Value = bool | int | float | str

_SIGN = 1 << 31
_FLOAT32_DIGITS = 9
_CONDITION = re.compile(r"\s*([A-Za-z0-9_.-]{1,31})\s*(==|!=|<=|>=|<|>)\s*(.*?)\s*")
_INTEGER = re.compile(r"-?[0-9]+")
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
_COMPARISONS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    "<=": operator.le,
    ">=": operator.ge,
    "<": operator.lt,
    ">": operator.gt,
}
_EQUALITY = ("==", "!=")


class StateError(Exception):
    """A value the game does not watch was asked for."""


class ConditionSyntaxError(ValueError):
    """A condition on a watched value that cannot be read."""


@dataclass(frozen=True, slots=True)
class State:
    """The watched values as they were at the start of the frame after frame frames ended."""

    frame: int
    values: Mapping[str, Value]

    def pick(self, names: Sequence[str]) -> dict[str, Value]:
        """The named values in the order asked, all of them when no name is given."""
        if not names:
            return dict(self.values)
        unknown = [name for name in names if name not in self.values]
        if unknown:
            raise StateError(_unknown(unknown, self.values))
        return {name: self.values[name] for name in names}


def read(response: StateReadResponse) -> State:
    return State(response.frame, {value.name: value_of(value) for value in response.values})


def value_of(watched: StateValue) -> Value:
    match watched.kind:
        case StateKind.I32:
            return watched.number - (watched.number & _SIGN) * 2
        case StateKind.U32:
            return watched.number
        case StateKind.F32:
            return _shortest_float32(watched.number)
        case StateKind.BOOL:
            return watched.number != 0
        case StateKind.TEXT:
            return watched.text


def _shortest_float32(bits: int) -> float:
    """The float with the fewest digits that is still the same single-precision number,
    so 0.1 watched as a float reads 0.1."""
    packed = struct.pack("<I", bits)
    (exact,) = struct.unpack("<f", packed)
    for digits in range(1, _FLOAT32_DIGITS + 1):
        shorter = float(f"{exact:.{digits}g}")
        if _packs_to(shorter, packed):
            return shorter
    return float(exact)


def _packs_to(number: float, packed: bytes) -> bool:
    try:
        return struct.pack("<f", number) == packed
    except OverflowError:
        return False


def text_of(value: Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def describe(state: State, names: Sequence[str] = ()) -> str:
    values = state.pick(names)
    lines = [f"frame {state.frame}"]
    if not values:
        lines.append("the game watches no values: see rc3ds_game.h")
    lines.extend(f"{name} = {text_of(value)}" for name, value in values.items())
    return "\n".join(lines)


def _unknown(unknown: Sequence[str], values: Mapping[str, Value]) -> str:
    asked = ", ".join(unknown)
    plural = "values" if len(unknown) > 1 else "a value"
    if not values:
        return f"the game watches no values, so not {asked}"
    return f"the game does not watch {plural} named {asked}; it watches {', '.join(values)}"


@dataclass(frozen=True, slots=True)
class Condition:
    """A watched value compared with a number, true or false, or a text in double quotes."""

    name: str
    comparison: str
    expected: Value

    def __str__(self) -> str:
        return f"{self.name} {self.comparison} {text_of(self.expected)}"

    def check(self, state: State) -> str | None:
        """None when the condition holds in state, else why it does not."""
        value = state.pick([self.name])[self.name]
        if not _comparable(value, self.expected, self.comparison):
            return f"{self} cannot hold: {self.name} is {_kind(value)}, {text_of(value)}"
        if _COMPARISONS[self.comparison](value, self.expected):
            return None
        return f"{self} does not hold: {self.name} is {text_of(value)}"


def parse_condition(text: str) -> Condition:
    """NAME OP VALUE, where OP is one of == != < <= > >=."""
    match = _CONDITION.fullmatch(text)
    if match is None:
        raise ConditionSyntaxError(
            f"{text!r} is not NAME OP VALUE with OP one of {' '.join(_COMPARISONS)}"
        )
    name, comparison, literal = match.groups()
    expected = _literal(literal, text)
    if isinstance(expected, bool | str) and comparison not in _EQUALITY:
        raise ConditionSyntaxError(f"{text!r} orders {_kind(expected)}; use == or !=")
    return Condition(name, comparison, expected)


def _literal(literal: str, text: str) -> Value:
    if literal in ("true", "false"):
        return literal == "true"
    if _INTEGER.fullmatch(literal):
        return int(literal)
    if _NUMBER.fullmatch(literal):
        return float(literal)
    if literal.startswith('"'):
        try:
            quoted = json.loads(literal)
        except json.JSONDecodeError:
            quoted = None
        if isinstance(quoted, str):
            return quoted
    raise ConditionSyntaxError(
        f"{text!r} compares with {literal!r}, not a number, true, false or a text in double quotes"
    )


def _kind(value: Value) -> str:
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, str):
        return "text"
    return "a number"


def _comparable(value: Value, expected: Value, comparison: str) -> bool:
    if _kind(value) != _kind(expected):
        return False
    return comparison in _EQUALITY or _kind(value) == "a number"
