"""The least of HTTP that the page needs: its files, a stream to it, and orders from it.

Whoever reaches the page can play the game and change its memory, so everything but the page's
own files takes the key that its link carries after the #, which browsers send to no server.
Another site that a browser shows cannot know it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import secrets
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import PurePath
from typing import Any, Self
from urllib.parse import urlsplit

KEY_HEADER = "x-rc3ds-key"
_FILES = {
    "/": "studio.html",
    "/studio.css": "studio.css",
    "/studio.js": "studio.js",
    "/chart.js": "chart.js",
    "/pixels.js": "pixels.js",
    "/values.js": "values.js",
    "/variables.js": "variables.js",
}
_KINDS = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' blob: data:"
)
_LONGEST_HEAD = 16 * 1024
_LONGEST_ORDER = 256 * 1024
_SECONDS_FOR_A_REQUEST = 10

Order = Callable[[Mapping[str, Any]], Awaitable[Any]]
"""Carries out what the page asks for and gives what the page is told: some JSON, or a File."""
Watch = Callable[[], AsyncGenerator[bytes, None]]
"""What a page is sent for as long as it is open."""


class OrderError(Exception):
    """An order that could not be carried out, and why."""


@dataclass(frozen=True, slots=True)
class File:
    kind: str
    content: bytes


class _RefusedError(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


@dataclass(frozen=True, slots=True)
class _Request:
    method: str
    path: str
    headers: Mapping[str, str]
    body: bytes


class Web:
    """Serves the page until closed."""

    def __init__(self, watch: Watch, order: Order, key: str | None = None) -> None:
        self.key = secrets.token_urlsafe(16) if key is None else key
        self._watch = watch
        self._order = order
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._server is not None:
            self._server.close()

    async def open(self, address: str, port: int) -> None:
        self._server = await asyncio.start_server(self._serve, address, port, limit=_LONGEST_HEAD)

    @property
    def port(self) -> int:
        assert self._server is not None
        port: int = self._server.sockets[0].getsockname()[1]
        return port

    def link(self, address: str) -> str:
        return f"http://{address}:{self.port}/#{self.key}"

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_SECONDS_FOR_A_REQUEST):
                request = await _read(reader)
            await self._answer(request, writer)
        except _RefusedError as refused:
            _head(writer, refused.status, "text/plain", len(refused.status))
            writer.write(refused.status.encode())
        except (TimeoutError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            with contextlib.suppress(OSError):
                writer.close()
                await writer.wait_closed()

    async def _answer(self, request: _Request, writer: asyncio.StreamWriter) -> None:
        if request.method == "GET" and request.path in _FILES:
            name = _FILES[request.path]
            content = resources.files(__package__).joinpath("page", name).read_bytes()
            kind = _KINDS[PurePath(name).suffix]
            _head(writer, "200 OK", f"{kind}; charset=utf-8", len(content))
            writer.write(content)
            await writer.drain()
            return
        if not hmac.compare_digest(request.headers.get(KEY_HEADER, "").encode(), self.key.encode()):
            raise _RefusedError("403 Forbidden")
        if (request.method, request.path) == ("GET", "/live"):
            await self._stream(writer)
        elif (request.method, request.path) == ("POST", "/order"):
            await self._carry_out(request, writer)
        else:
            raise _RefusedError("404 Not Found")

    async def _stream(self, writer: asyncio.StreamWriter) -> None:
        _head(writer, "200 OK", "application/octet-stream", None)
        async with contextlib.aclosing(self._watch()) as parts:
            async for part in parts:
                writer.write(part)
                await writer.drain()

    async def _carry_out(self, request: _Request, writer: asyncio.StreamWriter) -> None:
        try:
            order = json.loads(request.body)
        except ValueError:
            raise _RefusedError("400 Bad Request") from None
        if not isinstance(order, dict):
            raise _RefusedError("400 Bad Request")
        try:
            done = await self._order(order)
        except OrderError as error:
            answer = _json({"error": str(error)})
        else:
            answer = done if isinstance(done, File) else _json({"done": done})
        _head(writer, "200 OK", answer.kind, len(answer.content))
        writer.write(answer.content)
        await writer.drain()


def _json(told: Mapping[str, Any]) -> File:
    return File("application/json", json.dumps(told).encode())


async def _read(reader: asyncio.StreamReader) -> _Request:
    try:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
    except asyncio.LimitOverrunError:
        raise _RefusedError("431 Request Header Fields Too Large") from None
    start, *lines = head.rstrip("\r\n").split("\r\n")
    try:
        method, target, _ = start.split(" ")
        headers = {
            name.strip().lower(): value.strip()
            for name, value in (line.split(":", 1) for line in lines)
        }
        length = int(headers.get("content-length", "0"))
    except ValueError:
        raise _RefusedError("400 Bad Request") from None
    if not 0 <= length <= _LONGEST_ORDER:
        raise _RefusedError("413 Content Too Large")
    return _Request(method, urlsplit(target).path, headers, await reader.readexactly(length))


def _head(writer: asyncio.StreamWriter, status: str, kind: str, length: int | None) -> None:
    lines = [
        f"HTTP/1.1 {status}",
        f"Content-Type: {kind}",
        "Cache-Control: no-store",
        "Connection: close",
        f"Content-Security-Policy: {_POLICY}",
        "X-Content-Type-Options: nosniff",
        "Referrer-Policy: no-referrer",
    ]
    if length is not None:
        lines.append(f"Content-Length: {length}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
