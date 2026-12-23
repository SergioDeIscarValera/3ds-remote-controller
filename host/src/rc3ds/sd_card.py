"""The SD card of the console, which the agent serves, and a game that links the probe too."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from rc3ds.connection import Connection, ConnectionLostError, RemoteError, ResponseT
from rc3ds.protocol.codec import Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    DirectoryCreateRequest,
    DirectoryCreateResponse,
    DirectoryEntry,
    DirectoryListRequest,
    DirectoryListResponse,
    ErrorCode,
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
    PathDeleteRequest,
    PathDeleteResponse,
)

FILE_WRITE_CHUNK_SIZE = MAX_PAYLOAD
FILE_READ_CHUNK_SIZE = MAX_PAYLOAD - 4
FILE_TIMEOUT = 60.0
NO_FILES = (
    "the probe in this game is too old to reach the SD card: build the game again with the "
    "probe of this rc3ds, or stop it and ask the agent"
)

ProgressCallback = Callable[[int, int], None]


class TransferError(Exception):
    """A transfer finished in a state that cannot be trusted."""


def chunks(data: bytes, size: int) -> Iterable[bytes]:
    return (data[offset : offset + size] for offset in range(0, len(data), size))


def note_progress(on_progress: ProgressCallback | None, done: int, total: int) -> None:
    if on_progress is not None:
        on_progress(done, total)


async def abandon(connection: Connection, request: Message, reply_type: type[Message]) -> None:
    try:
        await connection.request(request, reply_type)
    except (RemoteError, ConnectionLostError, ProtocolError, OSError):
        return


class SdCard:
    """What the agent and the probe both offer: the files on the SD card."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    async def write_file(
        self, path: str, data: bytes, on_progress: ProgressCallback | None = None
    ) -> None:
        """Writes data to path on the SD card, replacing any file there once all of it arrived."""
        await self._ask(FileWriteBeginRequest(path, len(data)), FileWriteBeginResponse)
        try:
            await self._connection.pipeline(
                (FileWriteChunkRequest(chunk) for chunk in chunks(data, FILE_WRITE_CHUNK_SIZE)),
                FileWriteChunkResponse,
                lambda acknowledged: note_progress(on_progress, acknowledged.received, len(data)),
                timeout=FILE_TIMEOUT,
            )
            await self._ask(FileWriteFinishRequest(), FileWriteFinishResponse)
        except BaseException:
            await abandon(self._connection, FileWriteAbortRequest(), FileWriteAbortResponse)
            raise

    async def read_file(self, path: str, on_progress: ProgressCallback | None = None) -> bytes:
        first = await self._ask(FileReadRequest(path, 0, FILE_READ_CHUNK_SIZE), FileReadResponse)
        size = first.file_size
        step = len(first.data)
        """What the console gives at once, which is less in a game than in the agent."""
        if step == 0 and size > 0:
            raise TransferError(f"{path}: expected {size} bytes, received none")
        parts = [first.data]
        received = step
        note_progress(on_progress, received, size)

        def keep(chunk: FileReadResponse) -> None:
            nonlocal received
            if chunk.file_size != size or not chunk.data:
                raise TransferError(f"{path} changed while it was read")
            parts.append(chunk.data)
            received += len(chunk.data)
            note_progress(on_progress, received, size)

        if received < size:
            await self._connection.pipeline(
                (FileReadRequest(path, offset, step) for offset in range(received, size, step)),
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
            page = await self._ask(DirectoryListRequest(path, len(entries)), DirectoryListResponse)
            entries.extend(page.entries)
            if page.complete:
                return entries
            if not page.entries:
                raise TransferError(f"{path}: the console sent an empty page before the end")

    async def delete_path(self, path: str) -> None:
        await self._ask(PathDeleteRequest(path), PathDeleteResponse)

    async def create_directory(self, path: str) -> None:
        await self._ask(DirectoryCreateRequest(path), DirectoryCreateResponse)

    async def _ask(self, request: Message, reply_type: type[ResponseT]) -> ResponseT:
        try:
            return await self._connection.request(request, reply_type, timeout=FILE_TIMEOUT)
        except RemoteError as error:
            if error.code is not ErrorCode.UNKNOWN_TYPE:
                raise
            raise RemoteError(error.code, NO_FILES) from error
