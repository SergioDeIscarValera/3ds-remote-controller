from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from rc3ds import discovery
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
    Role,
    TitleDeleteRequest,
    TitleDeleteResponse,
    TitleLaunchRequest,
    TitleLaunchResponse,
)
from rc3ds.screenshot import Mirror, Screenshot

INSTALL_CHUNK_SIZE = MAX_PAYLOAD
FILE_WRITE_CHUNK_SIZE = MAX_PAYLOAD
FILE_READ_CHUNK_SIZE = MAX_PAYLOAD - 4
TITLE_MANAGER_TIMEOUT = 120.0
RESTART_CLOSE_TIMEOUT = 15.0
"""How long the agent may take to let the connection go once it has updated itself."""
FILE_TIMEOUT = 60.0

ProgressCallback = Callable[[int, int], None]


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
    restarted_build: int | None = None
    """The build the agent answered with after updating itself; None for any other title."""
    restart_seconds: float = 0.0


class Agent:
    """The operations the resident agent on the console offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        self._connection = connection
        self._client_name = client_name

    async def hello(self) -> HelloResponse:
        return await self._connection.hello(self._client_name)

    async def device_info(self) -> DeviceInfoResponse:
        return await self._connection.request(DeviceInfoRequest(), DeviceInfoResponse)

    async def screenshot(self, mirror: Mirror | None = None) -> Screenshot:
        """Both screens as the agent shows them now. A mirror spares it what did not change since
        the one before that it was given to."""
        try:
            return await (mirror or Mirror()).look(self._connection)
        except RemoteError as error:
            if error.code is not ErrorCode.UNKNOWN_TYPE:
                raise
            raise RemoteError(
                error.code, "this agent build takes no screenshots; install a newer one"
            ) from error

    async def launch(self, title_id: int, *, paused: bool = False) -> None:
        """Starts the title; paused holds a game that links the probe at its first frame."""
        await self._connection.request(
            TitleLaunchRequest(title_id, int(paused)), TitleLaunchResponse
        )

    async def delete(self, title_id: int) -> None:
        await self._connection.request(
            TitleDeleteRequest(title_id), TitleDeleteResponse, timeout=TITLE_MANAGER_TIMEOUT
        )

    async def install(
        self, cia: bytes, on_progress: ProgressCallback | None = None, *, title_id: int
    ) -> InstallReport:
        """Installs the CIA whose title id is title_id. When that is the agent itself, the
        agent starts its new build, and this returns once that build answers."""
        if not cia:
            raise ValueError("the title to install is empty")
        started = time.monotonic()
        await self._connection.request(
            InstallBeginRequest(len(cia), title_id),
            InstallBeginResponse,
            timeout=TITLE_MANAGER_TIMEOUT,
        )
        try:
            await self._connection.pipeline(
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
        report = InstallReport(
            len(cia), time.monotonic() - started, finish.write_ms, finish.finish_ms
        )
        if finish.relaunching:
            return await self._wait_for_new_build(report)
        return report

    async def _wait_for_new_build(self, report: InstallReport) -> InstallReport:
        address, port = self._connection.peer_address, self._connection.peer_port
        started = time.monotonic()
        await self._connection.wait_closed(RESTART_CLOSE_TIMEOUT)
        console = await discovery.wait_for(address, Role.AGENT, port=port)
        if console is None:
            raise TimeoutError(
                f"the agent at {address} updated itself but did not answer again in "
                f"{discovery.RETURN_TIMEOUT:g} s"
            )
        return dataclasses.replace(
            report, restarted_build=console.build, restart_seconds=time.monotonic() - started
        )

    async def write_file(
        self, path: str, data: bytes, on_progress: ProgressCallback | None = None
    ) -> None:
        """Writes data to path on the SD card, replacing any file there once all of it arrived."""
        await self._connection.request(
            FileWriteBeginRequest(path, len(data)), FileWriteBeginResponse, timeout=FILE_TIMEOUT
        )
        try:
            await self._connection.pipeline(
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

        await self._connection.pipeline(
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

    async def _abandon(self, request: Message, reply_type: type[Message]) -> None:
        try:
            await self._connection.request(request, reply_type)
        except (RemoteError, ConnectionLostError, ProtocolError, OSError):
            return


def _report(on_progress: ProgressCallback | None, done: int, total: int) -> None:
    if on_progress is not None:
        on_progress(done, total)
