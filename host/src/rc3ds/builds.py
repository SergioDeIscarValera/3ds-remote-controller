"""The ELFs of the builds this host has put on a console, by title.

A game that runs is compared with the build it started from, which the project's own
build has usually overwritten by then. The console works out the CRC-32 of the running
game's code and constants, which tell which build it is.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
import zlib
from dataclasses import replace
from pathlib import Path

from rc3ds.connection import RemoteError
from rc3ds.image import Image, ImageError
from rc3ds.probe import Probe
from rc3ds.protocol.messages import ErrorCode

CODE_ADDRESS = 0x00100000
"""Where the system puts every game's code."""
MOST_BUILDS = 12
"""How many builds of a title are kept; the ones used longest ago go first."""
_MOST_READ = 6
"""How many are at hand once read: a game that is changed goes from one to the next."""


def default_directory() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "rc3ds" / "builds"


class Builds:
    """The builds of one title."""

    def __init__(self, title_id: int, directory: Path | None = None) -> None:
        self.directory = (directory or default_directory()) / f"{title_id:016X}"

    def keep(self, elf: Path) -> Image:
        """Copies a build here unless it is here already, and reads it. The copy tells when it
        was built, and when it was used last. The image is of the copy, as the project's own
        ELF is soon that of another build."""
        image = Image.read(elf)
        code = image.code.data
        kept = self.directory / f"{image.digest:08x}-{zlib.crc32(code):08x}-{len(code):x}.elf"
        if not kept.exists():
            self.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as copy:
                copy.write(elf.read_bytes())
            built = elf.stat().st_mtime_ns
            Path(copy.name).replace(kept)
        else:
            built = kept.stat().st_mtime_ns
        os.utime(kept, ns=(time.time_ns(), built))
        self._drop_oldest()
        return _read(kept, image)

    def find(self, digest: int) -> Path | None:
        """The ELF of the build with this digest."""
        return next(self.directory.glob(f"{digest:08x}-*.elf"), None)

    def read(self, digest: int) -> Image | None:
        """The build with this digest."""
        path = self.find(digest)
        return None if path is None else _read(path)

    async def running(self, probe: Probe) -> Image | None:
        """The build that the console runs, when it is one of these."""
        digests: dict[int, int | None] = {}
        for path in reversed(self._by_age()):
            _, code, length = (int(part, 16) for part in path.stem.split("-"))
            if length not in digests:
                digests[length] = await _digest(probe, CODE_ADDRESS, length)
            if digests[length] == code and await _has_constants(probe, image := _read(path)):
                return image
        return None

    def _by_age(self) -> list[Path]:
        return sorted(self.directory.glob("*.elf"), key=lambda path: path.stat().st_atime_ns)

    def _drop_oldest(self) -> None:
        for path in self._by_age()[:-MOST_BUILDS]:
            path.unlink(missing_ok=True)


_images: dict[Path, Image] = {}
"""The builds read last, the latest at the end."""


def _read(kept: Path, image: Image | None = None) -> Image:
    """The image of a build that is kept. Its name tells what it holds, so it is read once at
    most, and not even that when it has just been read from somewhere else."""
    known = _images.pop(kept, None)
    if known is None:
        known = Image.read(kept) if image is None else replace(image, path=kept)
    _images[kept] = known
    while len(_images) > _MOST_READ:
        del _images[next(iter(_images))]
    return known


def keep_build(cia: Path, title_id: int) -> None:
    """Keeps the ELF that the build left beside a CIA, so its game can be changed as it runs."""
    elf = cia.with_suffix(".elf")
    with contextlib.suppress(ImageError, OSError):
        Builds(title_id).keep(elf)


async def _has_constants(probe: Probe, image: Image) -> bool:
    for segment in image.segments:
        if segment.writable or segment.executable:
            continue
        digest = await _digest(probe, segment.address, len(segment.data))
        if digest != zlib.crc32(segment.data):
            return False
    return True


async def _digest(probe: Probe, address: int, size: int) -> int | None:
    """None when the game has no such memory."""
    try:
        return await probe.digest_memory(address, size)
    except RemoteError as error:
        if error.code is ErrorCode.INVALID_ARGUMENT:
            return None
        raise
