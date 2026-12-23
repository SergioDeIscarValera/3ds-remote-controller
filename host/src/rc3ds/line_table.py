"""Reads which line of the source each instruction of a unit comes from.

A unit's table in .debug_line is a small program: each of its operations moves an address
and a line forward, and some add a row with both. It is read as GCC and the assembler write
it, in DWARF 4 and 5.
"""

from __future__ import annotations

import posixpath
import struct
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field

from rc3ds.dwarf_data import sleb, text, uleb

_WORD = struct.Struct("<I")

_COPY, _ADVANCE_ADDRESS, _ADVANCE_LINE, _SET_FILE = 1, 2, 3, 4
_CONST_ADD_ADDRESS, _FIXED_ADVANCE_ADDRESS = 8, 9
_END_SEQUENCE, _SET_ADDRESS = 1, 2

_PATH, _DIRECTORY = 1, 2
_FORM_TEXT, _FORM_LINE_TEXT, _FORM_STRING = 0x0E, 0x1F, 0x08
_FORM_NUMBER, _FORM_BYTE, _FORM_HALF, _FORM_BLOCK_16 = 0x0F, 0x0B, 0x05, 0x1E


@dataclass(frozen=True, slots=True)
class Row:
    """From this address on, to that of the next row, the code comes from this line."""

    address: int
    file: int
    line: int


@dataclass(frozen=True, slots=True)
class LineTable:
    files: dict[int, str]
    """The path of each file, by the number that the rows and the calls name it with."""
    _starts: list[int] = field(repr=False)
    _runs: list[tuple[int, list[Row]]] = field(repr=False)
    """Where each run of code ends, and its rows."""

    def at(self, address: int) -> Row | None:
        index = bisect_right(self._starts, address) - 1
        if index < 0 or address >= self._runs[index][0]:
            return None
        rows = self._runs[index][1]
        return rows[bisect_right(rows, address, key=lambda row: row.address) - 1]


@dataclass(frozen=True, slots=True)
class _Header:
    end: int
    program: int
    unit_of_address: int
    line_base: int
    line_range: int
    first_special: int
    operands: bytes


def read(
    lines: bytes, at: int, directory: str, texts: bytes = b"", line_texts: bytes = b""
) -> LineTable:
    """The table there, of a unit that was compiled in that directory."""
    length, version, *_ = struct.unpack_from("<IH", lines, at)
    end = at + 4 + length
    at += 6 + (2 if version >= 5 else 0)
    size = _WORD.unpack_from(lines, at)[0]
    at += 4
    program = at + size
    unit_of_address = lines[at]
    at += 2 if version >= 4 else 1
    _, line_base, line_range, first_special = struct.unpack_from("<BbBB", lines, at)
    at += 4
    operands = lines[at : at + first_special - 1]
    at += first_special - 1
    header = _Header(end, program, unit_of_address, line_base, line_range, first_special, operands)
    names = _Names(lines, texts, line_texts)
    files = names.of_dwarf_5(at) if version >= 5 else names.of_dwarf_4(at)
    runs = sorted(_runs(lines, header), key=lambda run: run[0])
    return LineTable(
        files={number: posixpath.join(directory, path) for number, path in files.items()},
        _starts=[start for start, _, _ in runs],
        _runs=[(end, rows) for _, end, rows in runs],
    )


def _runs(lines: bytes, header: _Header) -> Iterator[tuple[int, int, list[Row]]]:
    """Each run of code: where it starts, where it ends and its rows."""
    at = header.program
    address, file, line = 0, 1, 1
    rows: list[Row] = []
    while at < header.end:
        operation = lines[at]
        at += 1
        if operation >= header.first_special:
            moved = operation - header.first_special
            address += moved // header.line_range * header.unit_of_address
            line += header.line_base + moved % header.line_range
            _add(rows, address, file, line)
        elif operation == 0:
            size, at = uleb(lines, at)
            extended = lines[at]
            if extended == _END_SEQUENCE:
                if rows and rows[0].address < address:
                    yield rows[0].address, address, rows
                address, file, line, rows = 0, 1, 1, []
            elif extended == _SET_ADDRESS:
                address = _WORD.unpack_from(lines, at + 1)[0]
            at += size
        elif operation == _COPY:
            _add(rows, address, file, line)
        elif operation == _ADVANCE_ADDRESS:
            moved, at = uleb(lines, at)
            address += moved * header.unit_of_address
        elif operation == _ADVANCE_LINE:
            moved, at = sleb(lines, at)
            line += moved
        elif operation == _SET_FILE:
            file, at = uleb(lines, at)
        elif operation == _CONST_ADD_ADDRESS:
            address += (255 - header.first_special) // header.line_range * header.unit_of_address
        elif operation == _FIXED_ADVANCE_ADDRESS:
            address += struct.unpack_from("<H", lines, at)[0]
            at += 2
        else:
            for _ in range(header.operands[operation - 1]):
                _, at = uleb(lines, at)


def _add(rows: list[Row], address: int, file: int, line: int) -> None:
    """Of several lines for one address, the last is the one the code there is of."""
    if rows and rows[-1].address == address:
        rows.pop()
    rows.append(Row(address, file, line))


class _Names:
    """The directories and files that a table names."""

    def __init__(self, lines: bytes, texts: bytes, line_texts: bytes) -> None:
        self._lines = lines
        self._tables = {_FORM_TEXT: texts, _FORM_LINE_TEXT: line_texts}

    def of_dwarf_4(self, at: int) -> dict[int, str]:
        directories = [""]
        while self._lines[at]:
            directories.append(text(self._lines, at))
            at = self._lines.index(b"\0", at) + 1
        at += 1
        files: dict[int, str] = {}
        while self._lines[at]:
            name = text(self._lines, at)
            directory, at = uleb(self._lines, self._lines.index(b"\0", at) + 1)
            for _ in range(2):
                _, at = uleb(self._lines, at)
            files[len(files) + 1] = posixpath.join(directories[directory], name)
        return files

    def of_dwarf_5(self, at: int) -> dict[int, str]:
        directories, at = self._entries(at)
        files, _ = self._entries(at)
        paths = [str(entry.get(_PATH, "")) for entry in directories]
        return {
            number: posixpath.join(paths[int(entry.get(_DIRECTORY, 0))], str(entry.get(_PATH, "")))
            for number, entry in enumerate(files)
        }

    def _entries(self, at: int) -> tuple[list[dict[int, int | str]], int]:
        count = self._lines[at]
        at += 1
        layout = []
        for _ in range(count):
            content, at = uleb(self._lines, at)
            form, at = uleb(self._lines, at)
            layout.append((content, form))
        count, at = uleb(self._lines, at)
        entries = []
        for _ in range(count):
            entry: dict[int, int | str] = {}
            for content, form in layout:
                entry[content], at = self._value(form, at)
            entries.append(entry)
        return entries, at

    def _value(self, form: int, at: int) -> tuple[int | str, int]:
        if form in self._tables:
            return text(self._tables[form], _WORD.unpack_from(self._lines, at)[0]), at + 4
        if form == _FORM_STRING:
            return text(self._lines, at), self._lines.index(b"\0", at) + 1
        if form == _FORM_NUMBER:
            return uleb(self._lines, at)
        sizes = {_FORM_BYTE: 1, _FORM_HALF: 2, _FORM_BLOCK_16: 16}
        if form not in sizes:
            raise ValueError(f"a table of lines names its files in form {form:#x}")
        return int.from_bytes(self._lines[at : at + sizes[form]], "little"), at + sizes[form]
