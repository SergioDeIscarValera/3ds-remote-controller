"""Where addresses in a game fall in its source, read from the game's ELF.

The ELF is read here for its code; addr2line from devkitARM turns addresses
into functions and lines, inlined calls included.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

ADDR2LINE_VARIABLE = "RC3DS_ADDR2LINE"
ADDR2LINE = "arm-none-eabi-addr2line"

_ELF_MAGIC = b"\x7fELF"
_ELF32 = 1
_LITTLE_ENDIAN = 1
_ARM = 40
_PT_LOAD = 1
_PF_X = 1
_THUMB = 1
_UNKNOWN = "??"


class SymbolsError(Exception):
    """The ELF or addr2line cannot answer."""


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


def find_addr2line() -> str:
    """addr2line from $RC3DS_ADDR2LINE, else from $DEVKITARM, else from PATH."""
    chosen = os.environ.get(ADDR2LINE_VARIABLE)
    if chosen:
        return chosen
    devkitarm = os.environ.get("DEVKITARM")
    if devkitarm and (Path(devkitarm) / "bin" / ADDR2LINE).is_file():
        return str(Path(devkitarm) / "bin" / ADDR2LINE)
    found = shutil.which(ADDR2LINE)
    if found is None:
        raise SymbolsError(
            f"{ADDR2LINE} not found: install devkitARM, set DEVKITARM, "
            f"or set {ADDR2LINE_VARIABLE} to the program"
        )
    return found


def locate(
    elf: Path, addresses: Iterable[int], addr2line: str | None = None
) -> dict[int, tuple[Place, ...]]:
    """Each address's place, innermost first: a call inlined into another adds a place."""
    wanted = sorted(set(addresses))
    if not wanted:
        return {}
    program = addr2line or find_addr2line()
    command = [program, "-a", "-f", "-i", "-C", "-e", str(elf), *(f"{a:#x}" for a in wanted)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise SymbolsError(f"cannot run {program}: {error.strerror}") from None
    if result.returncode != 0:
        raise SymbolsError(f"{program} failed: {result.stderr.strip()}")
    return _parse(result.stdout, wanted)


def _parse(output: str, wanted: list[int]) -> dict[int, tuple[Place, ...]]:
    places: dict[int, list[Place]] = {}
    current: list[Place] | None = None
    lines = output.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("0x"):
            current = places.setdefault(int(line, 16), [])
            index += 1
            continue
        if current is None or index + 1 >= len(lines):
            raise SymbolsError(f"cannot read addr2line's answer: {line!r}")
        current.append(_place(line, lines[index + 1]))
        index += 2
    if sorted(places) != wanted:
        raise SymbolsError("addr2line did not answer for every address")
    return {address: tuple(found) for address, found in places.items()}


def _place(function: str, location: str) -> Place:
    location = location.split(" (discriminator", 1)[0]
    file, _, line = location.rpartition(":")
    return Place(
        None if function == _UNKNOWN else function,
        None if file in ("", _UNKNOWN) else file,
        int(line) if line.isdecimal() and line != "0" else None,
    )


def describe_places(places: Mapping[int, tuple[Place, ...]], address: int) -> list[str]:
    """The innermost place first, then each function it was inlined into."""
    found = places.get(address, ())
    if not found:
        return ["unknown"]
    return [str(found[0]), *(f"inlined into {place}" for place in found[1:])]
