from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TypeVar

from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.protocol.codec import Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    DeviceInfoRequest,
    DeviceInfoResponse,
    DirectoryCreateRequest,
    DirectoryCreateResponse,
    DirectoryEntry,
    DirectoryListRequest,
    DirectoryListResponse,
    FileReadRequest,
    FileReadResponse,
    FileWriteAbortRequest,
    FileWriteAbortResponse,
    FileWriteBeginRequest,
    FileWriteBeginResponse,
    FileWriteChunkRequest,
    FileWriteChunkResponse,
    FileWriteFinishRequest,
    FileWriteFinishResponse,
    HelloRequest,
    HelloResponse,
    InstallAbortRequest,
    InstallAbortResponse,
    InstallBeginRequest,
    InstallBeginResponse,
    InstallChunkRequest,
    InstallChunkResponse,
    InstallFinishRequest,
    InstallFinishResponse,
    PathDeleteRequest,
    PathDeleteResponse,
    TitleDeleteRequest,
    TitleDeleteResponse,
    TitleLaunchRequest,
    TitleLaunchResponse,
)

INSTALL_CHUNK_SIZE = MAX_PAYLOAD
FILE_WRITE_CHUNK_SIZE = MAX_PAYLOAD
FILE_READ_CHUNK_SIZE = MAX_PAYLOAD - 4
CHUNKS_IN_FLIGHT = 4
TITLE_MANAGER_TIMEOUT = 120.0
FILE_TIMEOUT = 60.0

ProgressCallback = Callable[[int, int], None]
ReplyT = TypeVar("ReplyT", bound=Message)


class TransferError(Exception):
    """A transfer finished in a state that cannot be trusted."""


def _chunks(data: bytes, size: int) -> Iterable[bytes]:
    return (data[offset : offset + size] for offset in range(0, len(data), size))


@dataclass(frozen=True, slots=True)
class InstallReport:
    size: int
    elapsed_seconds: float
    write_ms: int
    finish_ms: int


class Agent:
    """The operations the resident agent on the console offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        self._connection = connection
        self._client_name = client_name

    async def hello(self) -> HelloResponse:
        return await self._connection.request(HelloRequest(self._client_name), HelloResponse)

    async def device_info(self) -> DeviceInfoResponse:
        return await self._connection.request(DeviceInfoRequest(), DeviceInfoResponse)

    async def launch(self, title_id: int) -> None:
        await self._connection.request(TitleLaunchRequest(title_id), TitleLaunchResponse)

    async def delete(self, title_id: int) -> None:
        await self._connection.request(
            TitleDeleteRequest(title_id), TitleDeleteResponse, timeout=TITLE_MANAGER_TIMEOUT
        )

    async def install(
        self, cia: bytes, on_progress: ProgressCallback | None = None
    ) -> InstallReport:
        if not cia:
            raise ValueError("the title to install is empty")
        started = time.monotonic()
        await self._connection.request(
            InstallBeginRequest(len(cia)), InstallBeginResponse, timeout=TITLE_MANAGER_TIMEOUT
        )
        try:
            await self._pipeline(
                (InstallChunkRequest(chunk) for chunk in _chunks(cia, INSTALL_CHUNK_SIZE)),
                InstallChunkResponse,
                lambda acknowledged: _report(on_progress, acknowledged.received, len(cia)),
                timeout=TITLE_MANAGER_TIMEOUT,
            )
            finish = await self._connection.request(
                InstallFinishRequest(), InstallFinishResponse, timeout=TITLE_MANAGER_TIMEOUT
            )
        except BaseException:
            await self._abandon(InstallAbortRequest(), InstallAbortResponse)
            raise
        return InstallReport(
            len(cia), time.monotonic() - started, finish.write_ms, finish.finish_ms
        )

    async def write_file(
        self, path: str, data: bytes, on_progress: ProgressCallback | None = None
    ) -> None:
        """Writes data to path on the SD card, replacing any file there once all of it arrived."""
        await self._connection.request(
            FileWriteBeginRequest(path, len(data)), FileWriteBeginResponse, timeout=FILE_TIMEOUT
        )
        try:
            await self._pipeline(
                (FileWriteChunkRequest(chunk) for chunk in _chunks(data, FILE_WRITE_CHUNK_SIZE)),
                FileWriteChunkResponse,
                lambda acknowledged: _report(on_progress, acknowledged.received, len(data)),
                timeout=FILE_TIMEOUT,
            )
            await self._connection.request(
                FileWriteFinishRequest(), FileWriteFinishResponse, timeout=FILE_TIMEOUT
            )
        except BaseException:
            await self._abandon(FileWriteAbortRequest(), FileWriteAbortResponse)
            raise

    async def read_file(self, path: str, on_progress: ProgressCallback | None = None) -> bytes:
        first = await self._connection.request(
            FileReadRequest(path, 0, FILE_READ_CHUNK_SIZE), FileReadResponse, timeout=FILE_TIMEOUT
        )
        size = first.file_size
        parts = [first.data]
        received = len(first.data)
        _report(on_progress, received, size)

        def keep(chunk: FileReadResponse) -> None:
            nonlocal received
            if chunk.file_size != size or not chunk.data:
                raise TransferError(f"{path} changed while it was read")
            parts.append(chunk.data)
            received += len(chunk.data)
            _report(on_progress, received, size)

        await self._pipeline(
            (
                FileReadRequest(path, offset, FILE_READ_CHUNK_SIZE)
                for offset in range(received, size, FILE_READ_CHUNK_SIZE)
            ),
            FileReadResponse,
            keep,
            timeout=FILE_TIMEOUT,
        )
        data = b"".join(parts)
        if len(data) != size:
            raise TransferError(f"{path}: expected {size} bytes, received {len(data)}")
        return data

    async def list_directory(self, path: str) -> list[DirectoryEntry]:
        entries: list[DirectoryEntry] = []
        while True:
            page = await self._connection.request(
                DirectoryListRequest(path, len(entries)),
                DirectoryListResponse,
                timeout=FILE_TIMEOUT,
            )
            entries.extend(page.entries)
            if page.complete:
                return entries
            if not page.entries:
                raise TransferError(f"{path}: the console sent an empty page before the end")

    async def delete_path(self, path: str) -> None:
        await self._connection.request(
            PathDeleteRequest(path), PathDeleteResponse, timeout=FILE_TIMEOUT
        )

    async def create_directory(self, path: str) -> None:
        await self._connection.request(
            DirectoryCreateRequest(path), DirectoryCreateResponse, timeout=FILE_TIMEOUT
        )

    async def _pipeline(
        self,
        requests: Iterable[Message],
        reply_type: type[ReplyT],
        on_reply: Callable[[ReplyT], None],
        *,
        timeout: float,
    ) -> None:
        """Keeps CHUNKS_IN_FLIGHT requests outstanding and hands replies over in order."""
        in_flight: deque[asyncio.Task[ReplyT]] = deque()
        try:
            for request in requests:
                in_flight.append(self._connection.post(request, reply_type, timeout=timeout))
                if len(in_flight) == CHUNKS_IN_FLIGHT:
                    on_reply(await in_flight.popleft())
            while in_flight:
                on_reply(await in_flight.popleft())
        finally:
            for unconfirmed in in_flight:
                unconfirmed.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)

    async def _abandon(self, request: Message, reply_type: type[Message]) -> None:
        try:
            await self._connection.request(request, reply_type)
        except (RemoteError, ConnectionLostError, ProtocolError, OSError):
            return


def _report(on_progress: ProgressCallback | None, done: int, total: int) -> None:
    if on_progress is not None:
        on_progress(done, total)
