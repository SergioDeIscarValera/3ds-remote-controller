"""Lays out what a reload writes in the running game's memory.

New code goes straight to its place in an arena. What replaces parts of the game waits
beside it, with the list of what to copy where, for the probe to put in all at once.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from rc3ds.image import Image
from rc3ds.protocol.messages import LiveInfoResponse, MemoryCopy
from rc3ds.relink import Linked, Placed, Plan

_WORD_SIZE = 4
_BLOB_ALIGNMENT = 128
_MOST_PADDING = 32
_CLEARED = re.compile(rb"\0{32,}")
"""Zeros worth clearing in place instead of sending."""


@dataclass(frozen=True, slots=True)
class Arena:
    """Memory of the game that reloads put their code in, one after another."""

    address: int = 0
    size: int = 0
    used: int = 0
    live: int = 0
    """Where the code of the last start is: none before it can run any more."""

    @property
    def next(self) -> int:
        return self.address + self.used

    @property
    def free(self) -> int:
        return self.size - self.used

    def after(self, size: int, *, starts_over: bool) -> Arena:
        """The arena once size more bytes of it hold code."""
        used = min(self.used + size + -size % _BLOB_ALIGNMENT, self.size)
        return replace(self, used=used, live=self.used if starts_over else self.live)

    def from_its_start(self, size: int, homes: Iterable[Placed]) -> Arena | None:
        """The arena to be written again from its start, if size bytes reach no live code and
        none of the homes of variables."""
        end = self.address + size
        lived_in = any(home.address < end and home.end > self.address for home in homes)
        return Arena(self.address, self.size) if size <= self.live and not lived_in else None


@dataclass(frozen=True, slots=True)
class Staged:
    linked: Linked
    data: bytes
    """What goes into the arena, the code first."""
    copies: tuple[MemoryCopy, ...]
    copies_at: int = 0
    constructors_at: int = 0


def stage_patch(plan: Plan, address: int, info: LiveInfoResponse) -> Staged:
    linked = plan.link(address, info.islands, info.islands_size)
    data = bytearray(linked.blob)
    copies = tuple(_put(data, address, linked.writes))
    return Staged(linked, bytes(data), copies)


def stage_start(plan: Plan, address: int, info: LiveInfoResponse) -> Staged:
    """As stage_patch, with the lists of copies and constructors in the arena too, since a
    game may have thousands of variables."""
    linked = plan.link(address, info.islands, info.islands_size)
    data = bytearray(linked.blob)
    writes = _split(_join(linked.writes, plan.relink.started))
    copies = tuple(_put(data, address, writes))
    _align_words(data)
    copies_at = address + len(data)
    for copy in copies:
        data += struct.pack("<III", copy.target, copy.source, copy.size)
    constructors_at = address + len(data)
    data += struct.pack(f"<{len(linked.constructors)}I", *linked.constructors)
    return Staged(linked, bytes(data), copies, copies_at, constructors_at)


def _put(
    data: bytearray, address: int, writes: Iterable[tuple[int, bytes]]
) -> Iterator[MemoryCopy]:
    for target, new in writes:
        if _CLEARED.fullmatch(new):
            yield MemoryCopy(target, 0, len(new))
            continue
        _align_words(data)
        yield MemoryCopy(target, address + len(data), len(new))
        data += new


def _align_words(data: bytearray) -> None:
    data += bytes(-len(data) % _WORD_SIZE)


def _join(writes: Iterable[tuple[int, bytes]], started: Image) -> list[tuple[int, bytearray]]:
    """Makes one of the writes with nothing but padding between them."""
    joined: list[tuple[int, bytearray]] = []
    labels = set(started.labels.values())
    for target, new in sorted(writes):
        if joined:
            start, before = joined[-1]
            end = start + len(before)
            if end == target or (
                target - end < _MOST_PADDING
                and labels.isdisjoint(range(end, target))
                and _is_padding(started, end, target)
            ):
                before += bytes(target - end) + new
                continue
        joined.append((target, bytearray(new)))
    return joined


def _is_padding(started: Image, start: int, end: int) -> bool:
    segment = started.segment_at(start)
    before = started.item_before(end - 1)
    return segment is not None and end < segment.end and before is not None and before.end <= start


def _split(writes: Iterable[tuple[int, bytearray]]) -> Iterator[tuple[int, bytes]]:
    """Takes long runs of zeros out of the data around them."""
    for target, new in writes:
        at = 0
        for zeros in _CLEARED.finditer(new):
            if zeros.start() > at:
                yield target + at, bytes(new[at : zeros.start()])
            yield target + zeros.start(), bytes(zeros[0])
            at = zeros.end()
        if at < len(new):
            yield target + at, bytes(new[at:])
