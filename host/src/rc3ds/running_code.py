"""The code of a game that runs, and where it is in the source.

A game that was changed while it ran holds code from several builds, each at the
address its reload gave it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol

from rc3ds import symbols
from rc3ds.builds import Builds
from rc3ds.connection import RemoteError
from rc3ds.probe import Probe
from rc3ds.reload import Run, load_run
from rc3ds.symbols import Elf, Place

_CALL_SIZE = 4


class Code(Protocol):
    """What tells where in the source an address of a game is."""

    def follows_call(self, return_address: int) -> bool: ...

    def places(self, addresses: Iterable[int]) -> Mapping[int, tuple[Place, ...]]: ...


class ElfCode:
    """The code of a game that runs one build, the one in an ELF."""

    def __init__(self, path: Path) -> None:
        self._elf = Elf.read(path)

    def follows_call(self, return_address: int) -> bool:
        return self._elf.follows_call(return_address)

    def places(self, addresses: Iterable[int]) -> Mapping[int, tuple[Place, ...]]:
        return symbols.locate(self._elf.path, addresses)


class ReloadedCode:
    """The code of a game that this host reloaded, from every build it did it with."""

    def __init__(self, run: Run, builds: Builds) -> None:
        self._run = run
        self._builds = builds
        self._elves: dict[int, ElfCode | None] = {}

    def follows_call(self, return_address: int) -> bool:
        build, address = self._run.locate(return_address - _CALL_SIZE)
        code = self._code_of(build)
        return code is not None and code.follows_call(address + _CALL_SIZE)

    def places(self, addresses: Iterable[int]) -> Mapping[int, tuple[Place, ...]]:
        by_build: dict[int, dict[int, int]] = defaultdict(dict)
        found: dict[int, tuple[Place, ...]] = {}
        for address in addresses:
            build, in_elf = self._run.locate(address)
            by_build[build][address] = in_elf
        for build, wanted in by_build.items():
            code = self._code_of(build)
            places = {} if code is None else code.places(wanted.values())
            found |= {address: places.get(in_elf, ()) for address, in_elf in wanted.items()}
        return found

    def _code_of(self, build: int) -> ElfCode | None:
        if build not in self._elves:
            path = self._builds.find(build)
            self._elves[build] = None if path is None else ElfCode(path)
        return self._elves[build]


async def of(probe: Probe, title_id: int) -> Code | None:
    """The code of the game that runs, when this host installed or reloaded its build and
    has the program that finds source lines."""
    builds = Builds(title_id)
    try:
        symbols.find_addr2line()
        run = load_run(builds, (await probe.live_info()).run)
    except (symbols.SymbolsError, RemoteError):
        return None
    if run is not None:
        return ReloadedCode(run, builds)
    image = await builds.running(probe)
    return None if image is None else ElfCode(image.path)
