"""A game's ELF as the console holds it: its memory, its symbols and its relocations.

devkitARM links 3DS programs with --emit-relocs, so the ELF still says which words
are addresses. That is enough to compare two builds function by function, and to move
code from one build into the memory of the other.
"""

from __future__ import annotations

import mmap
import re
import struct
import zlib
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from pathlib import Path

from rc3ds.cpp_names import readable

_ELF_HEADER_SIZE = 52
_ARM = 40
_SECTION_SIZE = 40
_PROGRAM_HEADER_SIZE = 32
_SYMBOL_SIZE = 16
_PT_LOAD = 1
_SHT_SYMTAB = 2
_SHT_NOTE = 7
_SHT_REL = 9
_SHT_INIT_ARRAY = 14
_SHF_WRITE = 1
_SHF_ALLOC = 2
_SHF_EXECUTE = 4
_STT_OBJECT, _STT_FUNC, _STT_FILE, _STT_TLS = 1, 2, 4, 6
_STB_LOCAL = 0
_SHN_UNDEFINED = 0
_FIRST_RESERVED_SECTION = 0xFF00
_NT_GNU_BUILD_ID = 3
OFFSET_TABLE = "_GLOBAL_OFFSET_TABLE_"
_LOCAL_STATIC = re.compile(r"(.+)\.\d+$")


class ImageError(Exception):
    """The ELF cannot be read as a game's image."""


class Relocation(Enum):
    """What a relocated word holds, for the kinds a game's code and data use."""

    ADDRESS = "address"
    BRANCH = "branch"
    OTHER = "other"


_RELOCATIONS = {
    2: Relocation.ADDRESS,  # R_ARM_ABS32
    38: Relocation.ADDRESS,  # R_ARM_TARGET1
    1: Relocation.BRANCH,  # R_ARM_PC24
    28: Relocation.BRANCH,  # R_ARM_CALL
    29: Relocation.BRANCH,  # R_ARM_JUMP24
}
_IGNORED_RELOCATIONS = {0, 40}  # R_ARM_NONE, R_ARM_V4BX


class Mode(Enum):
    """What the bytes at an address of the code are."""

    ARM = "$a"
    THUMB = "$t"
    DATA = "$d"


class Kind(Enum):
    FUNCTION = "function"
    CONSTANT = "constant"
    VARIABLE = "variable"


@dataclass(frozen=True, slots=True, order=True)
class Key:
    """Names the same function or object in two builds of a game.

    A local symbol is told apart by the source file it came from, and a static local
    to a function, which the compiler numbers, by the function that uses it.
    """

    name: str
    file: str = ""
    turn: int = 0

    def __str__(self) -> str:
        return readable(self.name)


@dataclass(frozen=True, slots=True)
class Item:
    """A function, constant or variable and where the image holds it."""

    key: Key
    kind: Kind
    address: int
    size: int

    @property
    def end(self) -> int:
        return self.address + self.size


@dataclass(frozen=True, slots=True)
class Segment:
    address: int
    data: bytes
    memory_size: int
    writable: bool
    executable: bool

    @property
    def end(self) -> int:
        return self.address + self.memory_size


@dataclass(frozen=True, slots=True)
class Stamp:
    """What the linker marked a build with, which no other has, among its constants."""

    address: int
    data: bytes


@dataclass(frozen=True, slots=True)
class _Section:
    kind: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int


@dataclass(frozen=True, slots=True)
class _Symbol:
    name: str
    file: str
    kind: int
    local: bool
    address: int
    size: int
    section: int


@dataclass(frozen=True, eq=False)
class Image:
    path: Path
    entry: int
    segments: tuple[Segment, ...]
    items: tuple[Item, ...]
    labels: Mapping[str, int]
    """The other symbols, such as those the linker defines."""
    relocations: Mapping[int, tuple[Relocation, int]] = field(repr=False)
    """The words that hold an address or a branch, and their ELF relocation type."""
    modes: tuple[tuple[int, Mode], ...] = field(default=(), repr=False)
    """Where the code turns into another mode, in order."""
    thread_layout: tuple[tuple[str, int], ...] = field(default=(), repr=False)
    """Where a thread's block holds each thread-local variable."""
    offset_table: bytes = field(default=b"", repr=False)
    """Where the code looks up the places of some thread-local variables."""
    constructors: tuple[int, ...] = ()
    """The functions that run before main, in order."""
    stamp: Stamp | None = None

    @classmethod
    def read(cls, path: Path) -> Image:
        try:
            data = path.read_bytes()
        except OSError as error:
            raise ImageError(f"cannot read {path}: {error.strerror}") from None
        try:
            return _read(path, data)
        except struct.error:
            raise ImageError(f"{path} is cut short") from None

    @cached_property
    def by_key(self) -> dict[Key, Item]:
        return {item.key: item for item in self.items}

    @cached_property
    def _addresses(self) -> list[int]:
        return [item.address for item in self.items]

    @cached_property
    def _relocated(self) -> list[int]:
        return sorted(self.relocations)

    @cached_property
    def _boundaries(self) -> list[int]:
        """Where something in the constants starts: an item, or a place some code points to."""
        starts = {item.address for item in self.items}
        starts |= {segment.address + len(segment.data) for segment in self.segments}
        starts |= {self.stamp.address} if self.stamp is not None else set()
        starts |= {
            target
            for address, (kind, _) in self.relocations.items()
            if kind is Relocation.ADDRESS and (target := self.word(address)) is not None
        }
        return sorted(starts)

    def segment_at(self, address: int) -> Segment | None:
        for segment in self.segments:
            if segment.address <= address < segment.end:
                return segment
        return None

    def item_at(self, address: int) -> Item | None:
        item = self.item_before(address)
        return item if item is not None and address < item.end else None

    def item_before(self, address: int) -> Item | None:
        """The last item that starts at address or before it, whether it reaches it or not."""
        index = bisect_right(self._addresses, address) - 1
        return self.items[index] if index >= 0 else None

    def read_bytes(self, address: int, size: int) -> bytes:
        """What the image holds when it starts; memory past the file's data is zero."""
        segment = self.segment_at(address)
        if segment is None or address + size > segment.end:
            raise ImageError(f"{self.path} holds nothing at {address:#010x}")
        start = address - segment.address
        return segment.data[start : start + size].ljust(size, b"\0")

    def word(self, address: int) -> int | None:
        segment = self.segment_at(address)
        if segment is None or address + 4 > segment.address + len(segment.data):
            return None
        value: int = struct.unpack_from("<I", segment.data, address - segment.address)[0]
        return value

    def mode_at(self, address: int) -> Mode:
        index = bisect_right(self.modes, address, key=lambda mode: mode[0]) - 1
        return self.modes[index][1] if index >= 0 else Mode.ARM

    def caller(self, return_address: int) -> Item | None:
        """The function a call returns to at return_address, if the code has a call there."""
        if return_address % 4 or self.segment_at(return_address - 4) is not self.code:
            return None
        call = self.word(return_address - 4)
        if call is None or self.mode_at(return_address - 4) is not Mode.ARM:
            return None
        links = call & 0x0F000000 == 0x0B000000 or call & 0x0FFFFFF0 == 0x012FFF30
        return self.item_at(return_address - 4) if links else None

    def relocations_in(self, address: int, size: int) -> Iterator[tuple[int, Relocation, int]]:
        first = bisect_left(self._relocated, address)
        last = bisect_left(self._relocated, address + size)
        for at in self._relocated[first:last]:
            kind, number = self.relocations[at]
            yield at, kind, number

    def unnamed_end(self, address: int) -> int:
        """Where the constant without a name at address ends: a string, or an initial value.

        Nothing in the ELF says it, so it reaches to whatever starts next, and further
        when a string that starts here runs on, as when the linker shares its tail.
        """
        segment = self.segment_at(address)
        if segment is None:
            raise ImageError(f"{self.path} holds nothing at {address:#010x}")
        index = bisect_right(self._boundaries, address)
        end = segment.address + len(segment.data)
        if index < len(self._boundaries):
            end = min(end, self._boundaries[index])
        terminator = segment.data.find(b"\0", address - segment.address)
        if terminator >= 0 and _is_text(segment.data[address - segment.address : terminator]):
            end = max(end, segment.address + terminator + 1)
        return end

    def text_at(self, address: int, end: int) -> bytes | None:
        """The bytes of a constant without a name when it is a text, with its padding."""
        data = self.read_bytes(address, end - address)
        return data if data.endswith(b"\0") and _is_text(data.rstrip(b"\0")) else None

    def find_text(self, text: bytes, alignment: int) -> int | None:
        """Where the constants hold a text that has no name."""
        for segment in self.segments:
            if segment.writable or segment.executable:
                continue
            at = segment.data.find(text)
            while at >= 0:
                address = segment.address + at
                if address % alignment == 0 and self.item_at(address) is None:
                    return address
                at = segment.data.find(text, at + 1)
        return None

    @cached_property
    def code(self) -> Segment:
        for segment in self.segments:
            if segment.executable:
                return segment
        raise ImageError(f"{self.path} has no code")

    @cached_property
    def digest(self) -> int:
        """Tells this build from others: the CRC-32 of all it holds when it starts."""
        digest = 0
        for segment in self.segments:
            digest = zlib.crc32(segment.data, digest)
        return digest


@dataclass(frozen=True, slots=True)
class Contents:
    """What a build has in memory, without what an image tells of it."""

    segments: tuple[Segment, ...]
    stamp: Stamp | None

    @classmethod
    def read(cls, path: Path) -> Contents:
        """Takes far less time than reading the image of a large ELF."""
        try:
            with (
                path.open("rb") as file,
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                return cls(tuple(_segments(data, path)), _stamp(data, _sections(data)))
        except (OSError, ValueError, struct.error) as error:
            raise ImageError(f"cannot read {path}: {error}") from None


def _is_text(data: bytes) -> bool:
    return all(byte >= 0x20 or byte in b"\t\n\r\x1b" for byte in data)


def _read(path: Path, data: bytes) -> Image:
    if len(data) < _ELF_HEADER_SIZE or data[:4] != b"\x7fELF":
        raise ImageError(f"{path} is not an ELF file")
    if data[4] != 1 or data[5] != 1 or struct.unpack_from("<H", data, 18)[0] != _ARM:
        raise ImageError(f"{path} is not a 32-bit little-endian ARM ELF, as 3DS games are")
    entry = struct.unpack_from("<I", data, 24)[0]
    sections = _sections(data)
    symbols = list(_symbols(data, sections))
    if not symbols:
        raise ImageError(f"{path} has no symbols: it was stripped")
    relocations = dict(_relocations(data, sections))
    if not relocations:
        raise ImageError(f"{path} has no relocations: link it with -specs=3dsx.specs")
    segments = tuple(_segments(data, path))
    relocations = _kept_branches(relocations, segments)
    items = _items(symbols, sections, segments, relocations)
    return Image(
        path=path,
        entry=entry,
        segments=segments,
        items=items,
        labels=_labels(symbols, {item.address for item in items}),
        relocations=relocations,
        modes=tuple(_modes(symbols, sections)),
        thread_layout=tuple(
            sorted((symbol.name, symbol.address) for symbol in symbols if symbol.kind == _STT_TLS)
        ),
        offset_table=_offset_table(data, sections, symbols),
        constructors=tuple(_constructors(data, sections)),
        stamp=_stamp(data, sections),
    )


def _kept_branches(
    relocations: Mapping[int, tuple[Relocation, int]], segments: tuple[Segment, ...]
) -> dict[int, tuple[Relocation, int]]:
    """Without the calls to functions that were never defined: the linker made them nops."""
    code = next((segment for segment in segments if segment.executable), None)
    kept = {}
    for address, relocation in relocations.items():
        if relocation[0] is Relocation.BRANCH and code is not None:
            instruction = struct.unpack_from("<I", code.data, address - code.address)[0]
            if instruction & 0x0E000000 != 0x0A000000:
                continue
        kept[address] = relocation
    return kept


def _labels(symbols: list[_Symbol], named: set[int]) -> dict[str, int]:
    """The symbols that name no item, numbered where several share a name."""
    labels: dict[str, int] = {}
    turns: dict[str, int] = defaultdict(int)
    for symbol in sorted(symbols, key=lambda each: (each.address, each.name)):
        if symbol.address in named or symbol.name[0] in "$." or symbol.kind == _STT_TLS:
            continue
        turns[symbol.name] += 1
        turn = turns[symbol.name]
        labels[symbol.name if turn == 1 else f"{symbol.name}#{turn}"] = symbol.address
    return labels


def _constructors(data: bytes, sections: list[_Section]) -> Iterator[int]:
    for section in sections:
        if section.kind == _SHT_INIT_ARRAY:
            for (address,) in struct.iter_unpack(
                "<I", data[section.offset : section.offset + section.size]
            ):
                yield address


def _offset_table(data: bytes, sections: list[_Section], symbols: list[_Symbol]) -> bytes:
    """What the linker put right before the table that _GLOBAL_OFFSET_TABLE_ names."""
    end = next((each.address for each in symbols if each.name == OFFSET_TABLE), None)
    for section in sections:
        if section.flags & _SHF_ALLOC and section.size and section.address + section.size == end:
            return data[section.offset : section.offset + section.size]
    return b""


def _modes(symbols: list[_Symbol], sections: list[_Section]) -> Iterator[tuple[int, Mode]]:
    """Where the assembler's marks say that the code turns from one mode to another."""
    marks = sorted(
        (symbol.address, symbol.name[:2])
        for symbol in symbols
        if symbol.name[:2] in ("$a", "$t", "$d")
        and symbol.section < _FIRST_RESERVED_SECTION
        and sections[symbol.section].flags & _SHF_EXECUTE
    )
    last = None
    for address, mark in marks:
        if mark != last:
            yield address, Mode(mark)
        last = mark


def _sections(data: bytes | mmap.mmap) -> list[_Section]:
    headers = struct.unpack_from("<I", data, 32)[0]
    count = struct.unpack_from("<H", data, 48)[0]
    return [_section(data, headers + index * _SECTION_SIZE) for index in range(count)]


def _stamp(data: bytes | mmap.mmap, sections: list[_Section]) -> Stamp | None:
    for section in sections:
        if section.kind == _SHT_NOTE and section.flags & _SHF_ALLOC:
            note = data[section.offset : section.offset + section.size]
            if struct.unpack_from("<I", note, 8)[0] == _NT_GNU_BUILD_ID:
                return Stamp(section.address, note)
    return None


def _section(data: bytes | mmap.mmap, at: int) -> _Section:
    _, kind, flags, address, offset, size, link, info, _, _ = struct.unpack_from("<10I", data, at)
    return _Section(kind, flags, address, offset, size, link, info)


def _segments(data: bytes | mmap.mmap, path: Path) -> Iterator[Segment]:
    table = struct.unpack_from("<I", data, 28)[0]
    count = struct.unpack_from("<H", data, 44)[0]
    for index in range(count):
        kind, offset, address, _, file_size, memory_size, flags = struct.unpack_from(
            "<7I", data, table + index * _PROGRAM_HEADER_SIZE
        )
        if kind != _PT_LOAD or memory_size == 0:
            continue
        if offset + file_size > len(data):
            raise ImageError(f"{path} ends inside a segment")
        yield Segment(
            address,
            data[offset : offset + file_size],
            memory_size,
            writable=bool(flags & 2),
            executable=bool(flags & 1),
        )


def _text(table: bytes, offset: int) -> str:
    return table[offset : table.index(b"\0", offset)].decode("utf-8", "replace")


def _symbols(data: bytes, sections: list[_Section]) -> Iterator[_Symbol]:
    for section in sections:
        if section.kind != _SHT_SYMTAB:
            continue
        names = sections[section.link]
        strings = data[names.offset : names.offset + names.size]
        file = ""
        table = data[section.offset : section.offset + section.size]
        for name, value, size, info, _, index in struct.iter_unpack("<IIIBBH", table):
            kind = info & 0xF
            if kind == _STT_FILE:
                file = _text(strings, name)
                continue
            if index == _SHN_UNDEFINED or name == 0:
                continue
            local = info >> 4 == _STB_LOCAL
            yield _Symbol(
                _text(strings, name), file if local else "", kind, local, value, size, index
            )


def _relocations(
    data: bytes, sections: list[_Section]
) -> Iterator[tuple[int, tuple[Relocation, int]]]:
    for section in sections:
        if section.kind != _SHT_REL or not sections[section.info].flags & _SHF_ALLOC:
            continue
        table = data[section.offset : section.offset + section.size]
        for address, info in struct.iter_unpack("<II", table):
            number = info & 0xFF
            if number not in _IGNORED_RELOCATIONS:
                yield address, (_RELOCATIONS.get(number, Relocation.OTHER), number)


def _items(
    symbols: list[_Symbol],
    sections: list[_Section],
    segments: tuple[Segment, ...],
    relocations: Mapping[int, tuple[Relocation, int]],
) -> tuple[Item, ...]:
    """Every function and object with its key, in the order of their addresses."""
    chosen: dict[int, _Symbol] = {}
    for symbol in symbols:
        if symbol.name.startswith("$"):
            continue
        in_memory = (
            symbol.section < _FIRST_RESERVED_SECTION and sections[symbol.section].flags & _SHF_ALLOC
        )
        if not in_memory or symbol.kind not in (_STT_FUNC, _STT_OBJECT):
            continue
        address = symbol.address & ~1 if symbol.kind == _STT_FUNC else symbol.address
        other = chosen.get(address)
        if other is None or _preference(symbol) < _preference(other):
            chosen[address] = symbol
    starts = sorted(chosen)
    sized = [
        (address, chosen[address], _size(chosen[address], address, following, sections))
        for address, following in zip(starts, [*starts[1:], None], strict=True)
    ]
    users = _users(sized, segments, relocations)
    turns: dict[tuple[str, str], int] = defaultdict(int)
    items = []
    for address, symbol, size in sized:
        if size == 0:
            continue
        name = symbol.name
        if symbol.kind == _STT_OBJECT and symbol.local and (static := _LOCAL_STATIC.match(name)):
            name = f"{static[1]} in {users.get(address, '?')}"
        turn = turns[name, symbol.file]
        turns[name, symbol.file] += 1
        items.append(Item(Key(name, symbol.file, turn), _kind(symbol, sections), address, size))
    return tuple(items)


def _preference(symbol: _Symbol) -> tuple[int, bool, str]:
    """Of several names for one address, the one that covers the most, then a global one."""
    return -symbol.size, symbol.local, symbol.name


def _kind(symbol: _Symbol, sections: list[_Section]) -> Kind:
    if symbol.kind == _STT_FUNC:
        return Kind.FUNCTION
    writable = sections[symbol.section].flags & _SHF_WRITE
    return Kind.VARIABLE if writable else Kind.CONSTANT


def _size(symbol: _Symbol, address: int, following: int | None, sections: list[_Section]) -> int:
    """Assembly functions often have no size: they end where the next one starts."""
    if symbol.size or symbol.kind != _STT_FUNC:
        return symbol.size
    section = sections[symbol.section]
    end = section.address + section.size
    return (end if following is None else min(end, following)) - address


def _users(
    sized: list[tuple[int, _Symbol, int]],
    segments: tuple[Segment, ...],
    relocations: Mapping[int, tuple[Relocation, int]],
) -> dict[int, str]:
    """For each object some function points to, the first such function by name."""
    functions = [(at, symbol, size) for at, symbol, size in sized if symbol.kind == _STT_FUNC]
    starts = [address for address, _, _ in functions]
    code = next((segment for segment in segments if segment.executable), None)
    users: dict[int, str] = {}
    if code is None:
        return users
    for address, (kind, _) in relocations.items():
        offset = address - code.address
        if kind is not Relocation.ADDRESS or not 0 <= offset <= len(code.data) - 4:
            continue
        index = bisect_right(starts, address) - 1
        if index < 0 or address >= starts[index] + functions[index][2]:
            continue
        name = functions[index][1].name
        target: int = struct.unpack_from("<I", code.data, offset)[0]
        users[target] = min(name, users.get(target, name))
    return users
