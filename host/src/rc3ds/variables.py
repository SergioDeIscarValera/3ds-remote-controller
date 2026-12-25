"""Reads and writes any variable of a running game by its name in the source.

Takes expressions as a debugger does: player.position.x, balls[2], *title, or
draw.c:top and update::count for the ones that are static to a file or a function.
"""

from __future__ import annotations

import asyncio
import math
import re
import struct
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Collection, Iterator
from dataclasses import dataclass, replace
from pathlib import Path, PurePath

from rc3ds.builds import Builds
from rc3ds.connection import RemoteError
from rc3ds.dwarf import (
    Array,
    Base,
    Dwarf,
    Encoding,
    Enumeration,
    Pointer,
    Record,
    Type,
    Unit,
    Variable,
)
from rc3ds.probe import MOST_BYTES_A_READ, Probe
from rc3ds.relink import Relink, Running
from rc3ds.reload import load_run

_NAME = re.compile(
    r"(?:(?P<file>[\w.\-]+\.\w+):(?!:))?(?P<name>[A-Za-z_~][\w~]*(?:::[A-Za-z_~][\w~]*)*)"
)
_STEP = re.compile(r"\s*(?:(?:\.|->)\s*(?P<member>[A-Za-z_]\w*)|\[\s*(?P<index>-?\w+)\s*\])")
_MOST_ELEMENTS = 32
_MOST_TEXT = 96
_PAGE = 4096
_MOST_DEPTH = 6
_LISTED_LENGTH = 160
"""Characters a variable takes at most in the list of all of them."""
_FLOATS = {4: "<f", 8: "<d"}
_SIGNED = (Encoding.SIGNED, Encoding.SIGNED_CHARACTER)


class VariableError(Exception):
    """The game has no such variable, or it cannot hold what it was given."""


@dataclass(frozen=True, slots=True)
class Place:
    """A value in the game's memory."""

    address: int
    type: int
    bit_offset: int = 0
    bit_size: int | None = None
    indexed: int = 0
    """How many of the dimensions of its array were given an index."""


@dataclass(frozen=True, slots=True)
class Difference:
    """A value that is another than it was. name leads to it from the variable, as .x or [2]
    do, and is empty when it is the variable itself."""

    name: str
    was: str
    became: str


class Variables:
    """The variables of the game at the other end of a probe."""

    def __init__(
        self,
        probe: Probe,
        dwarf: Dwarf,
        home: Callable[[int], int],
        code: Callable[[], object] = lambda: None,
    ) -> None:
        """home tells where the running game has the variable at an address of the ELF, for as
        long as code gives the same."""
        self._code = code
        self._made_for = code()
        self._probe = probe
        self._dwarf = dwarf
        self._home = home

    @classmethod
    async def of(cls, probe: Probe, title_id: int, *, known: Path | None = None) -> Variables:
        """Those of the build that runs, which this host has installed or loaded, or which the
        caller knows it to be."""
        builds = Builds(title_id)
        if known is not None:
            builds.keep(known)
        info = await probe.live_info()
        run = load_run(builds, info.run)
        started = await builds.running(probe) if run is None else builds.read(run.started)
        loaded = started if run is None else builds.read(run.loaded)
        if started is None or loaded is None:
            raise VariableError(
                "the running game is none of the builds this host knows; install it with "
                "rc3ds install while its .elf is beside the .cia, or give --elf GAME.elf"
            )
        relink = Relink(started, loaded, loaded, Running() if run is None else run.running)

        def home(address: int) -> int:
            item = loaded.item_at(address)
            placed = None if item is None else relink.variable_home(item)
            if item is None or placed is None:
                raise VariableError("the running game does not have it: no code it runs uses it")
            return placed.address + address - item.address

        def code() -> object:
            now = load_run(builds, info.run)
            return now and (now.loaded, now.running)

        return cls(probe, Dwarf.read(loaded.path), home, code)

    @property
    def outdated(self) -> bool:
        """Whether some program has put other code into the game since."""
        return self._code() != self._made_for

    def names(self) -> list[str]:
        """The game's own variables, without those of its libraries. One that several files
        have comes with its file."""
        own = [each for unit in self._own_units() for each in unit.variables()]
        places: dict[str, set[int]] = defaultdict(set)
        for each in own:
            places[each.name].add(each.address)
        return sorted(
            {each.name if len(places[each.name]) == 1 else _with_file(each) for each in own}
        )

    async def lines(self, expressions: Collection[str]) -> AsyncIterator[str]:
        """NAME = VALUE for each, or for all of the game's own, cut short, when none is named."""
        names = list(expressions) or self.names()
        shown = await asyncio.gather(*map(self.show, names), return_exceptions=True)
        for name, value in zip(names, shown, strict=True):
            if isinstance(value, VariableError) and not expressions:
                continue
            if isinstance(value, BaseException):
                raise value
            line = f"{name} = {value}"
            whole = bool(expressions) or len(line) <= _LISTED_LENGTH
            yield line if whole else f"{line[:_LISTED_LENGTH]}..."

    def _own_units(self) -> list[Unit]:
        """The game's, or all when none was compiled for reloading."""
        own = [unit for unit in self._dwarf.units if unit.is_the_games]
        return own or list(self._dwarf.units)

    async def show(self, expression: str) -> str:
        """The value as C would write it."""
        place = await self.find(expression)
        size = self.size_of(place)
        if size == 0 or size > MOST_BYTES_A_READ:
            raise VariableError(f"{expression} takes {size} bytes, which cannot be shown at once")
        return await self._text(place, await self._read(place.address, size), 0)

    async def differences(self, place: Place, before: bytes, after: bytes) -> list[Difference]:
        """The single values in a variable that two contents of it tell apart."""
        return [
            Difference(name, was, became)
            for name, each, at in self._values(place, "", 0)
            if (was := await self._text(each, before[at:], 0))
            != (became := await self._text(each, after[at:], 0))
        ]

    def _values(self, place: Place, name: str, at: int) -> Iterator[tuple[str, Place, int]]:
        """The values in a variable that are of one piece, and how far in they lie."""
        kind = self._type_of(place)
        if isinstance(kind, Record):
            for member in kind.members:
                inside = Place(0, member.type, member.bit_offset, member.bit_size)
                step = f".{member.name}" if member.name else ""
                yield from self._values(inside, name + step, at + member.offset)
        elif isinstance(kind, Array) and kind.counts and not self._is_text(kind):
            each = Place(0, place.type, indexed=place.indexed + 1)
            if len(kind.counts) == 1:
                each = Place(0, kind.element)
            for index in range(kind.counts[0]):
                offset = index * self.size_of(each)
                yield from self._values(each, f"{name}[{index}]", at + offset)
        else:
            yield name, place, at

    async def whereabouts(self, expression: str) -> tuple[int, int]:
        """The address and the size of what holds the value."""
        place = await self.find(expression)
        return place.address, self.size_of(place)

    async def set(self, expression: str, value: str) -> None:
        place = await self.find(expression)
        size = self.size_of(place)
        bits = self._bits(place, value, size, expression)
        if place.bit_size is not None:
            whole = int.from_bytes(await self._read(place.address, 4), "little")
            mask = (1 << place.bit_size) - 1 << place.bit_offset
            number = int.from_bytes(bits, "little") << place.bit_offset
            bits = (whole & ~mask | number & mask).to_bytes(4, "little")
        try:
            await self._probe.write_memory(place.address, bits)
        except RemoteError:
            raise VariableError(f"{expression} is a constant, which cannot be set") from None

    async def find(self, expression: str) -> Place:
        text = expression.strip()
        if text.startswith("*"):
            place = await self.find(text[1:])
            return await self._element(place, 0, expression)
        found = _NAME.match(text)
        if found is None:
            raise VariableError(f"{expression!r} does not start with the name of a variable")
        variable = self._variable(found["name"], found["file"])
        place = Place(self._home(variable.address), variable.type)
        at = found.end()
        while at < len(text):
            step = _STEP.match(text, at)
            if step is None:
                raise VariableError(f"{text[at:]!r} in {expression!r} is not .MEMBER or [INDEX]")
            if step["member"] is not None:
                place = await self._member(place, step["member"], expression)
            else:
                place = await self._element(place, _integer(step["index"]), expression)
            at = step.end()
        return place

    def _variable(self, name: str, file: str | None) -> Variable:
        """The game's own before a library's, and one with exactly this name before a static
        of a function."""
        units = [unit for unit in self._dwarf.units if file in (None, PurePath(unit.file).name)]
        for the_games in (True, False):
            candidates = [
                each
                for unit in units
                if unit.is_the_games is the_games
                for each in unit.variables()
            ]
            found = [each for each in candidates if each.name == name] or [
                each for each in candidates if each.name.endswith(f"::{name}")
            ]
            if found:
                return _the_only(found, name)
        where = "" if file is None else f" in {file}"
        raise VariableError(f"the game has no variable {name}{where}")

    async def _member(self, place: Place, name: str, expression: str) -> Place:
        kind = self._dwarf.type_at(place.type)
        if isinstance(kind, Pointer):
            place = await self._element(place, 0, expression)
            kind = self._dwarf.type_at(place.type)
        found = self._member_of(kind, name)
        if found is None:
            raise VariableError(f"{expression} has no member {name}")
        return replace(found, address=place.address + found.address)

    def _member_of(self, kind: object, name: str) -> Place | None:
        """Looks into the members without a name too, as C does."""
        if not isinstance(kind, Record):
            return None
        for member in kind.members:
            if member.name == name:
                return Place(member.offset, member.type, member.bit_offset, member.bit_size)
        for member in kind.members:
            inside = self._dwarf.type_at(member.type)
            if member.name in ("", getattr(inside, "name", None)):
                found = self._member_of(inside, name)
                if found is not None:
                    return replace(found, address=member.offset + found.address)
        return None

    async def _element(self, place: Place, index: int, expression: str) -> Place:
        kind = self._type_of(place)
        if isinstance(kind, Array):
            count, *inner = kind.counts or (0,)
            if not 0 <= index < count:
                raise VariableError(f"{expression} goes past the {count} elements there are")
            stride = self._dwarf.size_of(kind.element) * math.prod(inner)
            address = place.address + index * stride
            if inner:
                return Place(address, place.type, indexed=place.indexed + 1)
            return Place(address, kind.element)
        if isinstance(kind, Pointer) and kind.target is not None:
            address = int.from_bytes(await self._read(place.address, 4), "little")
            if address == 0:
                raise VariableError(f"{expression} follows a null pointer")
            return Place(address + index * self._dwarf.size_of(kind.target), kind.target)
        raise VariableError(f"{expression} takes an element of something that has none")

    def _type_of(self, place: Place) -> Type:
        kind = self._dwarf.type_at(place.type)
        if isinstance(kind, Array) and place.indexed:
            return Array(kind.element, kind.counts[place.indexed :])
        return kind

    def size_of(self, place: Place) -> int:
        kind = self._type_of(place)
        if isinstance(kind, Array):
            return self._dwarf.size_of(kind.element) * math.prod(kind.counts)
        return self._dwarf.size_of(place.type)

    async def _read(self, address: int, size: int) -> bytes:
        try:
            return await self._probe.read_memory(address, size)
        except RemoteError:
            raise VariableError(f"the game has no memory at {address:#010x}") from None

    async def _text(self, place: Place, data: bytes, depth: int) -> str:
        kind = self._type_of(place)
        match kind:
            case Base():
                return _base_text(kind, _bits_of(data, place))
            case Enumeration():
                value = int.from_bytes(_bits_of(data, place)[: kind.size], "little")
                return kind.names.get(value, str(value))
            case Pointer():
                return await self._pointer_text(kind, int.from_bytes(data[:4], "little"))
            case Array():
                return await self._array_text(kind, data, depth)
            case Record() if depth < _MOST_DEPTH:
                parts = []
                for member in kind.members:
                    inside = Place(0, member.type, member.bit_offset, member.bit_size)
                    size = max(self._dwarf.size_of(member.type), 4 if member.bit_size else 0)
                    text = await self._text(
                        inside, data[member.offset : member.offset + size], depth + 1
                    )
                    parts.append(f"{member.name} = {text}" if member.name else text)
                return "{" + ", ".join(parts) + "}"
        return "{...}"

    async def _pointer_text(self, kind: Pointer, address: int) -> str:
        if address == 0:
            return "NULL"
        target = None if kind.target is None else self._dwarf.type_at(kind.target)
        if not _is_character(target):
            return f"{address:#010x}"
        try:
            in_page = _PAGE - address % _PAGE
            data = await self._probe.read_memory(address, min(_MOST_TEXT, in_page))
        except RemoteError:
            return f"{address:#010x}"
        return f"{address:#010x} {_quoted(data)}"

    async def _array_text(self, kind: Array, data: bytes, depth: int) -> str:
        element = self._dwarf.type_at(kind.element)
        if _is_character(element) and len(kind.counts) == 1:
            return _quoted(data)
        if depth >= _MOST_DEPTH or not kind.counts:
            return "{...}"
        inner = Array(kind.element, kind.counts[1:])
        stride = len(data) // kind.counts[0] if kind.counts[0] else 0
        parts = []
        for index in range(min(kind.counts[0], _MOST_ELEMENTS)):
            part = data[index * stride : (index + 1) * stride]
            if inner.counts:
                parts.append(await self._array_text(inner, part, depth + 1))
            else:
                parts.append(await self._text(Place(0, kind.element), part, depth + 1))
        if kind.counts[0] > _MOST_ELEMENTS:
            parts.append(f"... {kind.counts[0] - _MOST_ELEMENTS} more")
        return "{" + ", ".join(parts) + "}"

    def _bits(self, place: Place, value: str, size: int, expression: str) -> bytes:
        kind = self._type_of(place)
        text = value.strip()
        try:
            if isinstance(kind, Base) and kind.encoding is Encoding.FLOAT and size in _FLOATS:
                return struct.pack(_FLOATS[size], float(text))
            if isinstance(kind, Base | Enumeration | Pointer):
                return _whole_number(_number(text, kind), kind, size, place.bit_size)
        except (ValueError, OverflowError, struct.error):
            raise VariableError(f"{expression} cannot hold {value!r}") from None
        if isinstance(kind, Array) and self._is_text(kind):
            encoded = text.strip('"').encode() + b"\0"
            if len(encoded) > size:
                raise VariableError(f"{expression} holds at most {size - 1} bytes of text")
            return encoded.ljust(size, b"\0")
        raise VariableError(f"{expression} is not a single value; name one of its members")

    def _is_text(self, kind: Array) -> bool:
        element = self._dwarf.type_at(kind.element)
        return _is_character(element)


def _is_character(kind: Type | None) -> bool:
    """Whether it is a char: uint8_t and int8_t are numbers, though compiled the same."""
    return isinstance(kind, Base) and kind.name == "char"


def _whole_number(
    number: int, kind: Base | Enumeration | Pointer, size: int, bit_size: int | None
) -> bytes:
    signed = kind.encoding in _SIGNED if isinstance(kind, Base) else number < 0
    if bit_size is not None:
        lowest, limit = (-(1 << bit_size - 1), 1 << bit_size - 1) if signed else (0, 1 << bit_size)
        if not lowest <= number < limit:
            raise OverflowError
    return number.to_bytes(size, "little", signed=signed)


def _number(text: str, kind: Base | Enumeration | Pointer) -> int:
    if isinstance(kind, Enumeration):
        named = {name: value for value, name in kind.names.items()}
        if text in named:
            return named[text]
    if isinstance(kind, Base) and kind.encoding is Encoding.BOOLEAN and text in ("true", "false"):
        return int(text == "true")
    if isinstance(kind, Pointer) and text == "NULL":
        return 0
    if len(text) == 3 and text[0] == text[2] == "'":
        return ord(text[1])
    return _integer(text)


def _with_file(variable: Variable) -> str:
    return f"{PurePath(variable.file).name}:{variable.name}"


def _the_only(found: list[Variable], name: str) -> Variable:
    ways = sorted({_with_file(each) for each in found})
    if len(ways) > 1 and len({each.address for each in found}) > 1:
        raise VariableError(f"there are several {name}: write {' or '.join(ways)}")
    return found[0]


def _integer(text: str) -> int:
    try:
        return int(text, 0)
    except ValueError:
        raise VariableError(f"{text!r} is not an integer") from None


def _bits_of(data: bytes, place: Place) -> bytes:
    if place.bit_size is None:
        return data
    whole = int.from_bytes(data[:4], "little") >> place.bit_offset
    return (whole & (1 << place.bit_size) - 1).to_bytes(4, "little")


def _base_text(kind: Base, data: bytes) -> str:
    data = data[: kind.size]
    if kind.encoding is Encoding.FLOAT and kind.size in _FLOATS:
        return f"{struct.unpack(_FLOATS[kind.size], data)[0]:.7g}"
    number = int.from_bytes(data, "little", signed=kind.encoding in _SIGNED)
    if kind.encoding is Encoding.BOOLEAN:
        return "true" if number else "false"
    if _is_character(kind) and 0x20 <= number < 0x7F:
        return f"{number} '{chr(number)}'"
    return str(number)


def _quoted(data: bytes) -> str:
    text, ended, _ = data.partition(b"\0")
    shown = text.decode("utf-8", "backslashreplace").replace('"', '\\"').replace("\n", "\\n")
    return f'"{shown}"' + ("" if ended else "...")
