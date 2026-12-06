from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    DeviceInfoRequest,
    DeviceInfoResponse,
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
    TitleDeleteRequest,
    TitleDeleteResponse,
    TitleLaunchRequest,
    TitleLaunchResponse,
)

INSTALL_CHUNK_SIZE = MAX_PAYLOAD
CHUNKS_IN_FLIGHT = 4
TITLE_MANAGER_TIMEOUT = 120.0

ProgressCallback = Callable[[int, int], None]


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
            await self._send_chunks(cia, on_progress)
            finish = await self._connection.request(
                InstallFinishRequest(), InstallFinishResponse, timeout=TITLE_MANAGER_TIMEOUT
            )
        except BaseException:
            await self._abandon_install()
            raise
        return InstallReport(
            len(cia), time.monotonic() - started, finish.write_ms, finish.finish_ms
        )

    async def _send_chunks(self, cia: bytes, on_progress: ProgressCallback | None) -> None:
        in_flight: deque[asyncio.Task[InstallChunkResponse]] = deque()

        async def confirm_oldest() -> None:
            acknowledged = await in_flight.popleft()
            if on_progress is not None:
                on_progress(acknowledged.received, len(cia))

        try:
            for offset in range(0, len(cia), INSTALL_CHUNK_SIZE):
                chunk = InstallChunkRequest(cia[offset : offset + INSTALL_CHUNK_SIZE])
                in_flight.append(
                    self._connection.post(
                        chunk, InstallChunkResponse, timeout=TITLE_MANAGER_TIMEOUT
                    )
                )
                if len(in_flight) == CHUNKS_IN_FLIGHT:
                    await confirm_oldest()
            while in_flight:
                await confirm_oldest()
        finally:
            for unconfirmed in in_flight:
                unconfirmed.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)

    async def _abandon_install(self) -> None:
        try:
            await self._connection.request(InstallAbortRequest(), InstallAbortResponse)
        except (RemoteError, ConnectionLostError, ProtocolError, OSError):
            return
