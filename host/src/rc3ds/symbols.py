"""Where addresses in a game fall in its source, read from the game's ELF."""

from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from rc3ds.dwarf import Dwarf, DwarfError
from rc3ds.image import Image, ImageError

_ELF_MAGIC = b"\x7fELF"
_ELF32 = 1
_LITTLE_ENDIAN = 1
_ARM = 40
_PT_LOAD = 1
_PF_X = 1
_THUMB = 1


class SymbolsError(Exception):
    """The ELF cannot answer."""


@dataclass(frozen=True, slots=True)
class Segment:
    address: int
    data: bytes

    def __contains__(self, address: int) -> bool:
        return self.address <= address < self.address + len(self.data)

    def read(self, address: int, size: int) -> bytes | None:
        if address not in self or address + size > self.address + len(self.data):
            return None
        start = address - self.address
        return self.data[start : start + size]


@dataclass(frozen=True, slots=True)
class Elf:
    """The executable segments of a 32-bit little-endian ARM ELF."""

    path: Path
    code: tuple[Segment, ...]

    @classmethod
    def read(cls, path: Path) -> Elf:
        try:
            data = path.read_bytes()
        except OSError as error:
            raise SymbolsError(f"cannot read {path}: {error.strerror}") from None
        return cls(path, _code_segments(data, path))

    def contains_code(self, address: int) -> bool:
        return any(address in segment for segment in self.code)

    def follows_call(self, return_address: int) -> bool:
        """Whether the instruction before return_address is a call that returns there.

        An odd return address comes back to Thumb code, as bl and blx leave it.
        """
        if return_address & _THUMB:
            return self._follows_thumb_call(return_address - _THUMB)
        if return_address % 4:
            return False
        word = self._read(return_address - 4, 4)
        if word is None:
            return False
        instruction: int = struct.unpack("<I", word)[0]
        branch_and_link = instruction & 0x0F000000 == 0x0B000000 and instruction >> 28 != 0xF
        branch_and_exchange_immediate = instruction >> 25 == 0x7D
        branch_and_exchange_register = instruction & 0x0FFFFFF0 == 0x012FFF30
        return branch_and_link or branch_and_exchange_immediate or branch_and_exchange_register

    def _follows_thumb_call(self, address: int) -> bool:
        long_call = self._read(address - 4, 4)
        if long_call is not None:
            first: int
            second: int
            first, second = struct.unpack("<HH", long_call)
            if first & 0xF800 == 0xF000 and second & 0xD000 in (0xD000, 0xC000):
                return True
        short_call = self._read(address - 2, 2)
        if short_call is None:
            return False
        instruction: int = struct.unpack("<H", short_call)[0]
        return instruction & 0xFF87 == 0x4780

    def _read(self, address: int, size: int) -> bytes | None:
        for segment in self.code:
            data = segment.read(address, size)
            if data is not None:
                return data
        return None


def _code_segments(data: bytes, path: Path) -> tuple[Segment, ...]:
    if len(data) < 52 or data[:4] != _ELF_MAGIC:
        raise SymbolsError(f"{path} is not an ELF file")
    if data[4] != _ELF32 or data[5] != _LITTLE_ENDIAN:
        raise SymbolsError(f"{path} is not a 32-bit little-endian ELF, as 3DS games are")
    (machine,) = struct.unpack_from("<H", data, 18)
    if machine != _ARM:
        raise SymbolsError(f"{path} is not built for ARM")
    (table,) = struct.unpack_from("<I", data, 28)
    entry_size, count = struct.unpack_from("<HH", data, 42)
    if entry_size < 32 or table + entry_size * count > len(data):
        raise SymbolsError(f"{path} has a malformed program header table")
    segments = []
    for index in range(count):
        kind, offset, address, _, file_size, _, flags = struct.unpack_from(
            "<7I", data, table + index * entry_size
        )
        if kind != _PT_LOAD or not flags & _PF_X:
            continue
        if offset + file_size > len(data):
            raise SymbolsError(f"{path} ends inside a segment")
        segments.append(Segment(address, data[offset : offset + file_size]))
    if not segments:
        raise SymbolsError(f"{path} has no code")
    return tuple(segments)


@dataclass(frozen=True, slots=True)
class Place:
    """A function and source line; either is None when the ELF does not say."""

    function: str | None
    file: str | None
    line: int | None

    def __str__(self) -> str:
        where = self.file if self.line is None else f"{self.file}:{self.line}"
        if self.function is None:
            return "unknown" if self.file is None else f"in {where}"
        return self.function if self.file is None else f"{self.function} at {where}"


def locate(elf: Path, addresses: Iterable[int]) -> dict[int, tuple[Place, ...]]:
    """Each address's place, innermost first: a call inlined into another adds a place."""
    wanted = set(addresses)
    if not wanted:
        return {}
    try:
        dwarf = Dwarf.read(elf)
    except DwarfError:
        dwarf = None
    names = _Names(elf)
    try:
        return {address: _places(dwarf, names, address) for address in wanted}
    except (struct.error, IndexError, ValueError, DwarfError):
        raise SymbolsError(f"{elf} has debugging information that this cannot read") from None


def _places(dwarf: Dwarf | None, names: _Names, address: int) -> tuple[Place, ...]:
    unit = None if dwarf is None else dwarf.unit_of_code(address)
    sources = () if unit is None else unit.sources_of(address)
    if not sources:
        return (Place(names.at(address), None, None),)
    return tuple(
        Place(source.function or names.at(address), source.file, source.line) for source in sources
    )


class _Names:
    """What the symbols of an ELF call its functions, for those written in assembly."""

    def __init__(self, elf: Path) -> None:
        self._elf = elf

    def at(self, address: int) -> str | None:
        item = self._image.item_at(address) if self._image is not None else None
        return None if item is None else str(item.key)

    @cached_property
    def _image(self) -> Image | None:
        try:
            return Image.read(self._elf)
        except ImageError:
            return None


def describe_places(places: Mapping[int, tuple[Place, ...]], address: int) -> list[str]:
    """The innermost place first, then each function it was inlined into."""
    found = places.get(address, ())
    if not found:
        return ["unknown"]
    return [str(found[0]), *(f"inlined into {place}" for place in found[1:])]
