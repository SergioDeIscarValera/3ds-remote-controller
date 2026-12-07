"""The values a game watches through rc3ds_game.h, as the host reads them."""

from __future__ import annotations

import json
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rc3ds.protocol.messages import StateKind, StateReadResponse, StateValue

Value = bool | int | float | str

_SIGN = 1 << 31
_FLOAT32_DIGITS = 9


class StateError(Exception):
    """A value the game does not watch was asked for."""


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
