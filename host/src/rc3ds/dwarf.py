"""The variables and types a game's ELF describes in its debugging information.

Reads what GCC writes for 32-bit ARM, DWARF 4 and 5, and only the units that are asked
for: a game carries far more about its libraries than about itself.
"""

from __future__ import annotations

import struct
from bisect import bisect_right
from collections.abc import Container, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from pathlib import Path
from typing import Any, NamedTuple

from rc3ds import code_ranges, line_table
from rc3ds.dwarf_data import sleb, text, uleb
from rc3ds.line_table import LineTable

_COMPILE_UNIT = 0x11
_VARIABLE = 0x34
_ARRAY, _CLASS, _ENUMERATION, _MEMBER, _POINTER = 0x01, 0x02, 0x04, 0x0D, 0x0F
_REFERENCE, _STRUCTURE, _SUBROUTINE, _TYPEDEF, _UNION = 0x10, 0x13, 0x15, 0x16, 0x17
_INHERITANCE, _SUBRANGE, _BASE, _CONST, _ENUMERATOR = 0x1C, 0x21, 0x24, 0x26, 0x28
_VOLATILE, _RESTRICT, _NAMESPACE, _RVALUE_REFERENCE = 0x35, 0x37, 0x39, 0x42
_ATOMIC, _FUNCTION = 0x47, 0x2E
_RECORDS = {_STRUCTURE, _CLASS, _UNION}
_POINTERS = {_POINTER, _REFERENCE, _RVALUE_REFERENCE}
_QUALIFIERS = {_TYPEDEF, _CONST, _VOLATILE, _RESTRICT, _ATOMIC}
_SCOPES = {_NAMESPACE, _FUNCTION, *_RECORDS}
_INLINED, _CALL, _CALL_BEFORE_DWARF_5 = 0x1D, 0x48, 0x4109
_NOT_DEFINED_WITHIN = {_ARRAY, _ENUMERATION, _SUBROUTINE, _INLINED, _CALL, _CALL_BEFORE_DWARF_5}
"""Entries with no function nor variable of their own in them: what is in a call that was
inlined is described with its function as well."""

_AT_SIBLING, _AT_LOCATION, _AT_NAME, _AT_BYTE_SIZE, _AT_CONST_VALUE = 0x01, 0x02, 0x03, 0x0B, 0x1C
_AT_COMP_DIR = 0x1B
_AT_UPPER_BOUND, _AT_PRODUCER, _AT_COUNT, _AT_MEMBER_LOCATION = 0x2F, 0x25, 0x37, 0x38
_AT_ENCODING, _AT_SPECIFICATION, _AT_TYPE, _AT_ABSTRACT_ORIGIN = 0x3E, 0x47, 0x49, 0x31
_AT_BIT_SIZE, _AT_DATA_BIT_OFFSET = 0x0D, 0x6B
_AT_LOW_PC, _AT_HIGH_PC, _AT_RANGES, _AT_LINES = 0x11, 0x12, 0x55, 0x10
_AT_CALL_FILE, _AT_CALL_LINE = 0x58, 0x59

_FORM_REF4 = 0x13
_OP_ADDR = 0x03
_AT_DECLARATION = 0x3C
_FIELD = -_MEMBER
"""A member that each object has, and not one of the class, which is a variable."""
_UNIT_TYPE_COMPILE = 1
_RELOADABLE_OPTION = "-flive-patching"
"""What only the game's own files are compiled with, through probe.mk."""
_FIRST_RANGE = 16
"""From the start of a unit's table in .debug_aranges, its header and padding."""
_WORD = struct.Struct("<I")


class DwarfError(Exception):
    """The debugging information is missing or in a form this does not read."""


class Encoding(Enum):
    BOOLEAN = 0x02
    FLOAT = 0x04
    SIGNED = 0x05
    SIGNED_CHARACTER = 0x06
    UNSIGNED = 0x07
    UNSIGNED_CHARACTER = 0x08
    UTF = 0x10


@dataclass(frozen=True, slots=True)
class Base:
    name: str
    size: int
    encoding: Encoding


@dataclass(frozen=True, slots=True)
class Pointer:
    target: int | None
    """Where the debugging information describes what it points to; None for void."""
    size: int = 4


@dataclass(frozen=True, slots=True)
class Member:
    name: str
    offset: int
    type: int
    bit_offset: int = 0
    bit_size: int | None = None


@dataclass(frozen=True, slots=True)
class Record:
    """A struct, class or union."""

    name: str
    size: int
    members: tuple[Member, ...]


@dataclass(frozen=True, slots=True)
class Array:
    element: int
    counts: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Enumeration:
    name: str
    size: int
    names: Mapping[int, str]


@dataclass(frozen=True, slots=True)
class Opaque:
    """Something whose inside the debugging information does not give, such as a function."""

    name: str
    size: int = 0


Type = Base | Pointer | Record | Array | Enumeration | Opaque


@dataclass(frozen=True, slots=True)
class Variable:
    name: str
    """With the functions, namespaces or classes it is in, as in update::frames."""
    file: str
    """The source file its unit was compiled from."""
    address: int
    type: int
    """Where the debugging information describes its type."""


class _Abbreviation(NamedTuple):
    """How the entries that name it are laid out."""

    tag: int
    has_children: bool
    attributes: tuple[tuple[int, int, int], ...]
    size: int | None
    """What their values take; None when it depends on the values."""
    sibling: int | None
    """Where among their values is the one that tells where the next after its children is."""


@dataclass(frozen=True, slots=True)
class Source:
    """A function, and where in the source some code of it comes from."""

    function: str | None
    file: str | None
    line: int | None


@dataclass(slots=True)
class _Entry:
    offset: int
    tag: int
    has_children: bool
    values: dict[int, Any]
    end: int


@dataclass(frozen=True)
class Unit:
    """What was compiled from one source file."""

    file: str
    directory: str
    """Where the compiler ran."""
    producer: str
    """The compiler and the options it was given."""
    _dwarf: Dwarf = field(repr=False)
    _start: int
    _first: int
    _end: int
    _abbreviations: Mapping[int, _Abbreviation] = field(repr=False)
    _header: _Header = field(repr=False)

    @property
    def is_the_games(self) -> bool:
        """Whether the game's Makefile compiled it, and not whoever built a library."""
        return _RELOADABLE_OPTION in self.producer

    def variables(self) -> list[Variable]:
        """Those with a place in memory, function statics included."""
        found = []
        described: dict[int, tuple[str, int | None]] = {}
        for entry, scope in self._entries({_VARIABLE, _MEMBER}):
            name = entry.values.get(_AT_NAME)
            kind = entry.values.get(_AT_TYPE)
            if name is not None:
                described[entry.offset] = ("::".join((*scope, name)), kind)
            origin = entry.values.get(_AT_SPECIFICATION) or entry.values.get(_AT_ABSTRACT_ORIGIN)
            full, declared = described.get(entry.offset) or described.get(origin or 0, ("", None))
            kind = kind or declared
            address = _address(entry.values.get(_AT_LOCATION))
            if full and address and kind is not None:
                found.append(Variable(full, self.file, address, kind))
        return found

    def functions(self) -> list[int]:
        """Where its functions start."""
        return [
            entry.values[_AT_LOW_PC]
            for entry, _ in self._entries({_FUNCTION})
            if _AT_LOW_PC in entry.values
        ]

    def sources_of(self, address: int) -> tuple[Source, ...]:
        """The functions that the instruction at address is of, innermost first: those whose
        calls the compiler put their code in place of, then the one that it is in."""
        row = self._lines.at(address) if self._lines is not None else None
        file, line = (row.file, row.line) if row is not None else (0, 0)
        found = []
        for entry in reversed(self._around(address)):
            found.append(Source(self._name(entry), self._path(file), line or None))
            file = entry.values.get(_AT_CALL_FILE, 0)
            line = entry.values.get(_AT_CALL_LINE, 0)
        return tuple(found) or (Source(None, self._path(file), line or None),)

    def _path(self, file: int) -> str | None:
        return self._lines.files.get(file) if self._lines is not None and file else None

    @cached_property
    def _lines(self) -> LineTable | None:
        return self._dwarf._line_table(self._header, self.directory)

    @cached_property
    def _functions(self) -> dict[int, tuple[_Entry, tuple[str, ...]]]:
        """Its functions and their scopes, by where they are described."""
        return {entry.offset: (entry, scope) for entry, scope in self._entries({_FUNCTION})}

    def _around(self, address: int) -> list[_Entry]:
        """The function that has the address in it, and in turn the inlined calls that do."""
        for entry, _ in self._functions.values():
            if self._dwarf._holds(entry, self._header, address):
                return [entry, *self._inlined_around(entry, address)]
        return []

    def _inlined_around(self, function: _Entry, address: int) -> Iterator[_Entry]:
        at, depth = function.end, 1 if function.has_children else 0
        while depth:
            entry = self._dwarf._entry(at, self._header, self._abbreviations)
            at = entry.end
            if entry.tag == 0:
                depth -= 1
                continue
            holds = self._dwarf._holds(entry, self._header, address)
            if entry.tag == _INLINED and holds:
                yield entry
            after = entry.values.get(_AT_SIBLING)
            if entry.has_children and after is not None and not holds:
                at = after
            elif entry.has_children:
                depth += 1

    def _name(self, entry: _Entry) -> str | None:
        """The name of a function, that may be told where it is declared."""
        while True:
            _, scope = self._functions.get(entry.offset, (None, ()))
            name = entry.values.get(_AT_NAME)
            if name is not None:
                return "::".join((*scope, name))
            told = entry.values.get(_AT_ABSTRACT_ORIGIN) or entry.values.get(_AT_SPECIFICATION)
            if told is None:
                return None
            entry = self._dwarf._entry_at(told)

    def _entries(self, tags: Container[int]) -> Iterator[tuple[_Entry, tuple[str, ...]]]:
        """Those with one of the tags, and the names of what each is in. The others are the
        most by far, and are gone past unread where that can be."""
        dwarf, abbreviations = self._dwarf, self._abbreviations
        scopes: list[tuple[str, ...]] = [()]
        at = self._first
        while at < self._end and scopes:
            shape, values = dwarf._shape_at(at, abbreviations)
            if shape is None:
                scopes.pop()
                at = values
                continue
            tag, has_children, _, size, sibling = shape
            if sibling is not None and tag in _NOT_DEFINED_WITHIN:
                at = self._start + dwarf._word_at(values + sibling)
                continue
            name = None
            if size is not None and tag not in tags and not (has_children and tag in _SCOPES):
                at = values + size
            else:
                entry = dwarf._entry(at, self._header, abbreviations)
                at = entry.end
                if tag in tags:
                    yield entry, scopes[-1]
                if tag in _SCOPES:
                    name = entry.values.get(_AT_NAME)
            if has_children:
                scopes.append((*scopes[-1], name) if name else scopes[-1])


@dataclass(frozen=True, slots=True)
class _Header:
    start: int
    first: int
    end: int
    version: int
    address_size: int
    abbreviations: int


class Dwarf:
    """The debugging information of one ELF."""

    def __init__(self, sections: Mapping[str, bytes], path: Path) -> None:
        self._path = path
        self._info = sections.get(".debug_info", b"")
        self._abbrev = sections.get(".debug_abbrev", b"")
        self._strings = sections.get(".debug_str", b"")
        self._line_strings = sections.get(".debug_line_str", b"")
        self._ranges = sections.get(".debug_aranges", b"")
        self._lines = sections.get(".debug_line", b"")
        self._pieces = sections.get(".debug_rnglists", b"")
        self._pieces_before_5 = sections.get(".debug_ranges", b"")
        self._units: dict[int, Unit | None] = {}
        self._tables: dict[int, dict[int, _Abbreviation]] = {}
        self._types: dict[int, Type] = {}
        if not self._info or not self._abbrev:
            raise DwarfError(f"{path} says nothing about its variables: compile the game with -g")

    @classmethod
    def read(cls, path: Path) -> Dwarf:
        try:
            data = path.read_bytes()
        except OSError as error:
            raise DwarfError(f"cannot read {path}: {error.strerror}") from None
        try:
            return cls(_debug_sections(data), path)
        except (struct.error, IndexError, ValueError):
            raise DwarfError(f"{path} is not a whole ELF file") from None

    @cached_property
    def units(self) -> tuple[Unit, ...]:
        units = (self._unit(header) for header in self._headers)
        return tuple(unit for unit in units if unit is not None)

    def unit_of_code(self, address: int) -> Unit | None:
        """What the code at address was compiled from, found without reading every unit."""
        index = bisect_right(self._code, address, key=lambda each: each[0]) - 1
        if index < 0 or address >= self._code[index][1]:
            return None
        return self._unit(self._header_of(self._code[index][2]))

    @cached_property
    def _code(self) -> list[tuple[int, int, int]]:
        """Where each piece of code starts and ends, and where its unit is described."""
        found = []
        at = 0
        while at + 12 <= len(self._ranges):
            length, _, unit = struct.unpack_from("<IHI", self._ranges, at)
            end = at + 4 + length
            for place in range(at + _FIRST_RANGE, end - 7, 8):
                start, size = struct.unpack_from("<II", self._ranges, place)
                if size:
                    found.append((start, start + size, unit))
            at = end
        return sorted(found)

    def _unit(self, header: _Header) -> Unit | None:
        if header.start not in self._units:
            self._units[header.start] = self._read_unit(header)
        return self._units[header.start]

    def _root(self, header: _Header) -> _Entry:
        return self._entry(header.first, header, self._table(header.abbreviations))

    def _line_table(self, header: _Header, directory: str) -> LineTable | None:
        at = self._root(header).values.get(_AT_LINES)
        if at is None:
            return None
        return line_table.read(self._lines, at, directory, self._strings, self._line_strings)

    def _holds(self, entry: _Entry, header: _Header, address: int) -> bool:
        """Whether an instruction is in what the entry describes."""
        low, high = entry.values.get(_AT_LOW_PC), entry.values.get(_AT_HIGH_PC)
        if low is not None and high is not None:
            return bool(low <= address < (high if high > low else low + high))
        pieces = entry.values.get(_AT_RANGES)
        if pieces is None:
            return False
        base = self._root(header).values.get(_AT_LOW_PC, 0)
        if header.version >= 5:
            found = code_ranges.of_dwarf_5(self._pieces, pieces, base)
        else:
            found = code_ranges.of_dwarf_4(self._pieces_before_5, pieces, base)
        return any(start <= address < end for start, end in found)

    def _entry_at(self, offset: int) -> _Entry:
        header = self._header_of(offset)
        return self._entry(offset, header, self._table(header.abbreviations))

    def _read_unit(self, header: _Header) -> Unit | None:
        abbreviations = self._table(header.abbreviations)
        root = self._entry(header.first, header, abbreviations)
        if root.tag != _COMPILE_UNIT:
            return None
        return Unit(
            file=root.values.get(_AT_NAME, ""),
            directory=root.values.get(_AT_COMP_DIR, ""),
            producer=root.values.get(_AT_PRODUCER, ""),
            _dwarf=self,
            _start=header.start,
            _first=root.end if root.has_children else header.end,
            _end=header.end,
            _abbreviations=abbreviations,
            _header=header,
        )

    @cached_property
    def _headers(self) -> tuple[_Header, ...]:
        headers = []
        at = 0
        while at + 11 <= len(self._info):
            length, version = struct.unpack_from("<IH", self._info, at)
            end = at + 4 + length
            if version == 5:
                kind, address_size, abbreviations = struct.unpack_from("<BBI", self._info, at + 6)
                first = at + 12
                if kind != _UNIT_TYPE_COMPILE:
                    first = end
            elif version in (3, 4):
                abbreviations, address_size = struct.unpack_from("<IB", self._info, at + 6)
                first = at + 11
            else:
                raise DwarfError(f"{self._path} has DWARF {version}, which this does not read")
            if first < end:
                headers.append(_Header(at, first, end, version, address_size, abbreviations))
            at = end
        return tuple(headers)

    def type_at(self, offset: int) -> Type:
        """The type described there, through its typedefs and qualifiers."""
        known = self._types.get(offset)
        if known is None:
            known = self._types[offset] = self._type(offset)
        return known

    def size_of(self, offset: int) -> int:
        kind = self.type_at(offset)
        if not isinstance(kind, Array):
            return kind.size
        size = self.size_of(kind.element)
        for count in kind.counts:
            size *= count
        return size

    def _header_of(self, offset: int) -> _Header:
        for header in self._headers:
            if header.start <= offset < header.end:
                return header
        raise DwarfError(f"{self._path} refers to a type it does not describe")

    def _type(self, offset: int) -> Type:
        header = self._header_of(offset)
        table = self._table(header.abbreviations)
        entry = self._entry(offset, header, table)
        values = entry.values
        name = values.get(_AT_NAME, "")
        if entry.tag in _QUALIFIERS:
            return self.type_at(values[_AT_TYPE]) if _AT_TYPE in values else Opaque("void")
        if entry.tag == _BASE:
            try:
                return Base(name, values[_AT_BYTE_SIZE], Encoding(values[_AT_ENCODING]))
            except ValueError:
                return Opaque(name, values[_AT_BYTE_SIZE])
        if entry.tag in _POINTERS:
            return Pointer(values.get(_AT_TYPE))
        children = list(self._children(entry, header, table)) if entry.has_children else []
        if entry.tag in _RECORDS:
            return Record(name, values.get(_AT_BYTE_SIZE, 0), tuple(_members(children)))
        if entry.tag == _ARRAY:
            counts = tuple(_count(each.values) for each in children if each.tag == _SUBRANGE)
            return Array(values[_AT_TYPE], counts)
        if entry.tag == _ENUMERATION:
            names = {
                each.values[_AT_CONST_VALUE]: each.values[_AT_NAME]
                for each in children
                if each.tag == _ENUMERATOR
            }
            return Enumeration(name, values.get(_AT_BYTE_SIZE, 4), names)
        return Opaque(
            "function" if entry.tag == _SUBROUTINE else name, values.get(_AT_BYTE_SIZE, 0)
        )

    def _children(
        self, parent: _Entry, header: _Header, table: Mapping[int, _Abbreviation]
    ) -> Iterator[_Entry]:
        depth, at = 0, parent.end
        while at < header.end:
            entry = self._entry(at, header, table)
            at = entry.end
            if entry.tag == 0:
                if depth == 0:
                    return
                depth -= 1
                continue
            if depth == 0:
                yield entry
            if entry.has_children:
                depth += 1

    def _table(self, offset: int) -> dict[int, _Abbreviation]:
        table = self._tables.get(offset)
        if table is None:
            table = self._tables[offset] = dict(_abbreviations(self._abbrev, offset))
        return table

    def _shape_at(
        self, at: int, table: Mapping[int, _Abbreviation]
    ) -> tuple[_Abbreviation | None, int]:
        """How the entry there is laid out, None if it ends its siblings, and where its
        values start."""
        code = self._info[at]
        if code < 0x80:
            at += 1
        else:
            code, at = uleb(self._info, at)
        return (table[code] if code else None), at

    def _word_at(self, at: int) -> int:
        word: int = _WORD.unpack_from(self._info, at)[0]
        return word

    def _entry(self, at: int, header: _Header, table: Mapping[int, _Abbreviation]) -> _Entry:
        offset = at
        shape, at = self._shape_at(at, table)
        if shape is None:
            return _Entry(offset, 0, False, {}, at)
        values: dict[int, Any] = {}
        for attribute, form, constant in shape.attributes:
            values[attribute], at = self._value(form, constant, at, header)
        return _Entry(offset, shape.tag, shape.has_children, values, at)

    def _value(self, form: int, constant: int, at: int, header: _Header) -> tuple[Any, int]:
        info = self._info
        fixed = _FIXED.get(form)
        if fixed is not None:
            return fixed.unpack_from(info, at)[0], at + fixed.size
        match form:
            case _ if form == _FORM_REF4:
                return header.start + _WORD.unpack_from(info, at)[0], at + 4
            case 0x0E:  # strp
                return text(self._strings, _WORD.unpack_from(info, at)[0]), at + 4
            case 0x1F:  # line_strp
                return text(self._line_strings, _WORD.unpack_from(info, at)[0]), at + 4
            case 0x08:  # string
                end = info.index(b"\0", at)
                return info[at:end].decode("utf-8", "replace"), end + 1
            case 0x19:  # flag_present
                return True, at
            case 0x21:  # implicit_const
                return constant, at
            case 0x18 | 0x09:  # exprloc, block
                size, at = uleb(info, at)
                return info[at : at + size], at + size
            case 0x0A:  # block1
                size = info[at]
                return info[at + 1 : at + 1 + size], at + 1 + size
            case 0x03:  # block2
                size = struct.unpack_from("<H", info, at)[0]
                return info[at + 2 : at + 2 + size], at + 2 + size
            case 0x04:  # block4
                size = _WORD.unpack_from(info, at)[0]
                return info[at + 4 : at + 4 + size], at + 4 + size
            case 0x0D:  # sdata
                return sleb(info, at)
            case 0x0F:  # udata
                return uleb(info, at)
            case 0x15:  # ref_udata
                value, at = uleb(info, at)
                return header.start + value, at
            case 0x11 | 0x12:  # ref1, ref2
                size = form - 0x10
                return header.start + int.from_bytes(info[at : at + size], "little"), at + size
            case 0x1E:  # data16
                return info[at : at + 16], at + 16
        raise DwarfError(f"{self._path} has debugging information of form {form:#x}")


_FIXED = {
    0x01: _WORD,  # addr
    0x05: struct.Struct("<H"),  # data2
    0x06: _WORD,  # data4
    0x07: struct.Struct("<Q"),  # data8
    0x0B: struct.Struct("<B"),  # data1
    0x0C: struct.Struct("<B"),  # flag
    0x10: _WORD,  # ref_addr
    0x17: _WORD,  # sec_offset
    0x20: struct.Struct("<Q"),  # ref_sig8
}
_SIZES = {
    **{form: each.size for form, each in _FIXED.items()},
    **{_FORM_REF4: 4, 0x0E: 4, 0x1F: 4, 0x19: 0, 0x21: 0, 0x11: 1, 0x12: 2, 0x1E: 16},
}
"""What the values of a form take, for the forms where that is always the same."""


def _members(children: list[_Entry]) -> Iterator[Member]:
    for each in children:
        values = each.values
        if each.tag not in (_FIELD, _INHERITANCE) or _AT_TYPE not in values:
            continue
        offset = values.get(_AT_MEMBER_LOCATION, 0)
        if not isinstance(offset, int):
            continue
        bits, size = values.get(_AT_DATA_BIT_OFFSET, 0), values.get(_AT_BIT_SIZE)
        if size is not None:
            offset, bits = offset + bits // 32 * 4, bits % 32
        yield Member(values.get(_AT_NAME, ""), offset, values[_AT_TYPE], bits, size)


def _count(values: Mapping[int, Any]) -> int:
    count = values.get(_AT_COUNT)
    if isinstance(count, int):
        return count
    last = values.get(_AT_UPPER_BOUND)
    return last + 1 if isinstance(last, int) and last != 0xFFFFFFFF else 0


def _address(location: object) -> int | None:
    if not isinstance(location, bytes) or len(location) != 5 or location[0] != _OP_ADDR:
        return None
    address: int = _WORD.unpack_from(location, 1)[0]
    return address


def _abbreviations(data: bytes, at: int) -> Iterator[tuple[int, _Abbreviation]]:
    while True:
        code, at = uleb(data, at)
        if code == 0:
            return
        tag, at = uleb(data, at)
        has_children = data[at] != 0
        at += 1
        attributes = []
        while True:
            attribute, at = uleb(data, at)
            form, at = uleb(data, at)
            constant = 0
            if form == 0x21:
                constant, at = sleb(data, at)
            if attribute == 0 and form == 0:
                break
            attributes.append((attribute, form, constant))
        yield code, _abbreviation(tag, has_children, tuple(attributes))


def _abbreviation(
    tag: int, has_children: bool, attributes: tuple[tuple[int, int, int], ...]
) -> _Abbreviation:
    size: int | None = 0
    sibling = None
    for attribute, form, _ in attributes:
        if attribute == _AT_SIBLING and form == _FORM_REF4:
            sibling = size
        of_the_form = _SIZES.get(form)
        size = None if size is None or of_the_form is None else size + of_the_form
    if tag == _MEMBER and all(attribute != _AT_DECLARATION for attribute, _, _ in attributes):
        tag = _FIELD
    return _Abbreviation(tag, has_children, attributes, size, sibling)


def _debug_sections(data: bytes) -> dict[str, bytes]:
    if data[:4] != b"\x7fELF":
        raise ValueError
    headers = _WORD.unpack_from(data, 32)[0]
    count, names = struct.unpack_from("<HH", data, 48)
    table = [struct.unpack_from("<10I", data, headers + 40 * index) for index in range(count)]
    strings = data[table[names][4] : table[names][4] + table[names][5]]
    return {
        name: data[section[4] : section[4] + section[5]]
        for section in table
        if (name := text(strings, section[0])).startswith(".debug_")
    }
