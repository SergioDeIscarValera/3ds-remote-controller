"""Remembers which instructions of the running game a program puts jumps in place of.

A profiler and a debugger put the game's own instructions back when they are done. One that is
killed cannot, and its jumps lead to memory that the next program takes for its own work. So
each notes the instructions before it takes their place, and whoever is next at work on the
game gives them back first.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from pathlib import Path

_INSTRUCTION = struct.Struct("<II")


class Leftovers:
    def __init__(self, path: Path) -> None:
        self._path = path

    def note(self, instructions: Mapping[int, int]) -> None:
        """Remembers the instructions at some addresses, beside those noted before."""
        noted = self.instructions
        if instructions.items() <= noted.items():
            return
        entries = (noted | dict(instructions)).items()
        beside = self._path.with_suffix(".new")
        beside.write_bytes(b"".join(_INSTRUCTION.pack(*each) for each in entries))
        beside.replace(self._path)

    @property
    def instructions(self) -> dict[int, int]:
        try:
            return dict(_INSTRUCTION.iter_unpack(self._path.read_bytes()))
        except FileNotFoundError:
            return {}

    def forget(self) -> None:
        """The game has all of its instructions back."""
        self._path.unlink(missing_ok=True)
