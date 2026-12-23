"""Reads the pieces that the code of a function or of an inlined call is in, when the compiler
did not leave it all together. Each piece is where it starts and where it ends."""

from __future__ import annotations

import struct
from collections.abc import Iterator

from rc3ds.dwarf_data import uleb

_PAIR, _WORD = struct.Struct("<II"), struct.Struct("<I")
_END, _OFFSETS, _BASE, _START_AND_END, _START_AND_LENGTH = 0, 4, 5, 6, 7
_NEW_BASE = 0xFFFFFFFF


def of_dwarf_5(lists: bytes, at: int, base: int) -> Iterator[tuple[int, int]]:
    while (kind := lists[at]) != _END:
        at += 1
        if kind == _OFFSETS:
            start, at = uleb(lists, at)
            end, at = uleb(lists, at)
            yield base + start, base + end
        elif kind == _BASE:
            base = _WORD.unpack_from(lists, at)[0]
            at += 4
        elif kind == _START_AND_END:
            yield _PAIR.unpack_from(lists, at)
            at += 8
        elif kind == _START_AND_LENGTH:
            start = _WORD.unpack_from(lists, at)[0]
            length, at = uleb(lists, at + 4)
            yield start, start + length
        else:
            raise ValueError(f"pieces of code of kind {kind}")


def of_dwarf_4(lists: bytes, at: int, base: int) -> Iterator[tuple[int, int]]:
    while (piece := _PAIR.unpack_from(lists, at)) != (0, 0):
        at += 8
        start, end = piece
        if start == _NEW_BASE:
            base = end
        else:
            yield base + start, base + end
