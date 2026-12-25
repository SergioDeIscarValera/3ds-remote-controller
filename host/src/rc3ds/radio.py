"""Keeps a console's radio awake.

It goes to sleep after some 300 ms without traffic, and then what the host sends waits 120 ms
for it, at times over 400, where an awake one answers in 10. An empty datagram every so often
keeps it up. Nobody listens at the port it goes to, so the console's programs never see it.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import time
from collections.abc import Iterator

from rc3ds.places import make_private, place

PERIOD = 0.15
_DISCARD = 9
_SILENT = "silent"


async def keep_awake(address: str) -> None:
    """Goes on until it is cancelled."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as radio:
        radio.setblocking(False)
        while True:
            if not _silent(address):
                with contextlib.suppress(OSError):
                    radio.sendto(b"", (address, _DISCARD))
            await asyncio.sleep(PERIOD)


@contextlib.contextmanager
def silence(address: str, seconds: float) -> Iterator[None]:
    """Has all programs of this user let the radio of a console sleep while the block runs, for
    so many seconds at most."""
    word = place(address, _SILENT)
    make_private(word.parent)
    word.touch()
    until = time.time() + seconds
    os.utime(word, (until, until))
    try:
        yield
    finally:
        word.unlink(missing_ok=True)


def _silent(address: str) -> bool:
    try:
        return place(address, _SILENT).stat().st_mtime > time.time()
    except OSError:
        return False


class Vigil:
    """Keeps awake for a while the consoles that were used, as they are likely to be again."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self._kept: dict[str, asyncio.Task[None]] = {}

    def begin(self, address: str) -> None:
        """Starts the while over, if it had begun."""
        before = self._kept.get(address)
        if before is not None:
            before.cancel()
        self._kept[address] = asyncio.create_task(self._keep(address))

    async def _keep(self, address: str) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self._seconds):
                await keep_awake(address)
