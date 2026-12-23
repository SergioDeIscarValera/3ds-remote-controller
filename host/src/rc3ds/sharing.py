"""Lets this user's other programs reach a console through the one that keeps it open.

A console serves one client at a time. A program that stays connected, such as the studio,
would keep every other out, so it listens on a socket that only this user can open, and what
others ask there goes to the console between its own requests. They skip the pairing's
handshake too. Nothing changes for them but where they connect, which session.connect decides.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from socket import SOCK_STREAM
from typing import Self

from rc3ds.connection import Connection
from rc3ds.protocol.codec import Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    ErrorResponse,
    FileWriteAbortRequest,
    FileWriteBeginRequest,
    FileWriteFinishRequest,
    HelloRequest,
    InstallAbortRequest,
    InstallBeginRequest,
    InstallFinishRequest,
    ScreenChangesRequest,
    ScreenChangesResponse,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
    StopsGoOnRequest,
    StopsSetRequest,
)
from rc3ds.screenshot import read_block

_BEGINNINGS = {FileWriteBeginRequest.TYPE, InstallBeginRequest.TYPE}
_ENDS = {
    FileWriteFinishRequest.TYPE: FileWriteBeginRequest.TYPE,
    FileWriteAbortRequest.TYPE: FileWriteBeginRequest.TYPE,
    InstallFinishRequest.TYPE: InstallBeginRequest.TYPE,
    InstallAbortRequest.TYPE: InstallBeginRequest.TYPE,
}
_UNDO: dict[int, tuple[Message, ...]] = {
    FileWriteBeginRequest.TYPE: (FileWriteAbortRequest(),),
    InstallBeginRequest.TYPE: (InstallAbortRequest(),),
    StopsSetRequest.TYPE: (StopsSetRequest(0, 0, 0, 0, 0, 0), StopsGoOnRequest()),
}
_Reply = tuple[int, bytes]
_SOCKET = "sock"


def place(address: str, port: int, kind: str) -> Path:
    """A file of this user about a console, which its programs find by its address."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base is None:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "rc3ds" / f"{address}-{port}.{kind}"


def make_private(directory: Path) -> None:
    """Has a directory of this user exist, which nobody else can look into."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)


async def join(host: str, port: int) -> Connection | None:
    """A connection to the console through the program that shares it, if one does."""
    if sys.platform == "win32":
        return None
    try:
        addresses = await _addresses(host, port)
    except OSError:
        return None
    for address in addresses:
        with contextlib.suppress(OSError):
            ends = await asyncio.open_unix_connection(place(address, port, _SOCKET))
            return Connection(*ends, peer=(address, port))
    return None


async def _addresses(host: str, port: int) -> list[str]:
    """Where a name leads, since a program that shares a console knows it by its address."""
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=SOCK_STREAM)
    return [str(address[0]) for *_, address in found]


@dataclass(eq=False, slots=True)
class _Guest:
    writer: asyncio.StreamWriter
    block: bytes = b""
    """The picture it asked for last, of which it reads the rest."""
    unfinished: set[int] = field(default_factory=set)
    """What it began that the console gives up when its client leaves."""

    def note(self, kind: int, payload: bytes) -> bool:
        """Whether it begins something with this that it had not begun."""
        if kind in _BEGINNINGS or (kind == StopsSetRequest.TYPE and any(payload)):
            begins = kind not in self.unfinished
            self.unfinished.add(kind)
            return begins
        self.unfinished.discard(_ENDS.get(kind, kind))
        return False

    def answer(self, request: FrameHeader, reply: _Reply) -> None:
        kind, payload = reply
        header = FrameHeader(FrameKind.RESPONSE, kind, request.request_id, len(payload))
        self.writer.write(header.encode() + payload)


class Sharing:
    """Shares a connection while the block runs. What a guest leaves unfinished it undoes, as
    the console does when a client of its own leaves."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._place = place(connection.peer_address, connection.peer_port, _SOCKET)
        self._server: asyncio.Server | None = None
        self._guests: set[_Guest] = set()

    async def __aenter__(self) -> Self:
        if sys.platform != "win32":
            make_private(self._place.parent)
            self._place.unlink(missing_ok=True)
            self._server = await asyncio.start_unix_server(self._serve, self._place)
            self._place.chmod(0o600)
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._server is None:
            return
        self._server.close()
        self._place.unlink(missing_ok=True)
        for guest in self._guests:
            guest.writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        guest = _Guest(writer)
        self._guests.add(guest)
        answering: set[asyncio.Task[None]] = set()
        try:
            while True:
                request = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
                payload = await reader.readexactly(request.payload_length)
                begins = guest.note(request.type, payload)
                reply = self._ask(guest, request.type, payload)
                task = asyncio.create_task(self._pass_on(guest, request, reply, begins))
                answering.add(task)
                task.add_done_callback(answering.discard)
        except (asyncio.IncompleteReadError, OSError, ProtocolError):
            pass
        finally:
            for each in answering:
                each.cancel()
            self._guests.discard(guest)
            with contextlib.suppress(OSError):
                writer.close()
            await self._undo(guest)

    async def _undo(self, guest: _Guest) -> None:
        with contextlib.suppress(Exception):
            for request in [each for begun in guest.unfinished for each in _UNDO[begun]]:
                await self._connection.forward(request.TYPE, request.encode())

    async def _pass_on(
        self, guest: _Guest, request: FrameHeader, reply: Awaitable[_Reply], begins: bool
    ) -> None:
        try:
            answer = await reply
            if begins and answer[0] == ErrorResponse.TYPE:
                guest.unfinished.discard(request.type)
            guest.answer(request, answer)
            await guest.writer.drain()
        except Exception:
            guest.writer.close()

    def _ask(self, guest: _Guest, kind: int, payload: bytes) -> Awaitable[_Reply]:
        """The tasks that await these start in the order in which the guest asked, and so do
        its requests reach the console."""
        if kind == HelloRequest.TYPE:
            return self._greet()
        if kind == ScreenshotReadRequest.TYPE:
            return self._read(guest, ScreenshotReadRequest.decode(payload))
        if kind == ScreenChangesRequest.TYPE:
            return self._picture(guest, kind, payload, _start_of_changes)
        if kind == ScreenshotRequest.TYPE:
            return self._picture(guest, kind, payload, _start_of_screenshot)
        return self._connection.forward(kind, payload)

    async def _greet(self) -> _Reply:
        greeting = self._connection.greeting
        assert greeting is not None
        return greeting.TYPE, greeting.encode()

    async def _read(self, guest: _Guest, wanted: ScreenshotReadRequest) -> _Reply:
        part = guest.block[wanted.offset : wanted.offset + wanted.length]
        return ScreenshotReadResponse.TYPE, ScreenshotReadResponse(part).encode()

    async def _picture(
        self,
        guest: _Guest,
        kind: int,
        payload: bytes,
        start_of: Callable[[bytes], tuple[bytes, int]],
    ) -> _Reply:
        """The console keeps the rest of one picture, so it is read before anyone has it take
        another."""
        async with self._connection.picture:
            answer = await self._connection.forward(kind, payload)
            if answer[0] != ErrorResponse.TYPE:
                start, size = start_of(answer[1])
                guest.block = start + await read_block(self._connection, len(start), size)
        return answer


def _start_of_changes(reply: bytes) -> tuple[bytes, int]:
    """What of the block came with the reply, and the size of it all."""
    changes = ScreenChangesResponse.decode(reply)
    return changes.data, changes.size


def _start_of_screenshot(reply: bytes) -> tuple[bytes, int]:
    return b"", ScreenshotResponse.decode(reply).size
