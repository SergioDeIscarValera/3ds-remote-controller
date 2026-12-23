from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass

from rc3ds import discovery
from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    DeviceInfoRequest,
    DeviceInfoResponse,
    ErrorCode,
    HelloResponse,
    InstallAbortRequest,
    InstallAbortResponse,
    InstallBeginRequest,
    InstallBeginResponse,
    InstallChunkRequest,
    InstallChunkResponse,
    InstallFinishRequest,
    InstallFinishResponse,
    Role,
    TitleDeleteRequest,
    TitleDeleteResponse,
    TitleLaunchRequest,
    TitleLaunchResponse,
)
from rc3ds.screenshot import Mirror, Screenshot
from rc3ds.sd_card import ProgressCallback, SdCard, abandon, chunks, note_progress

INSTALL_CHUNK_SIZE = MAX_PAYLOAD
TITLE_MANAGER_TIMEOUT = 120.0
RESTART_CLOSE_TIMEOUT = 15.0
"""How long the agent may take to let the connection go once it has updated itself."""


@dataclass(frozen=True, slots=True)
class InstallReport:
    size: int
    elapsed_seconds: float
    write_ms: int
    finish_ms: int
    restarted_build: int | None = None
    """The build the agent answered with after updating itself; None for any other title."""
    restart_seconds: float = 0.0


class Agent(SdCard):
    """The operations the resident agent on the console offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        super().__init__(connection)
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
                (InstallChunkRequest(chunk) for chunk in chunks(cia, INSTALL_CHUNK_SIZE)),
                InstallChunkResponse,
                lambda acknowledged: note_progress(on_progress, acknowledged.received, len(cia)),
                timeout=TITLE_MANAGER_TIMEOUT,
            )
            finish = await self._connection.request(
                InstallFinishRequest(), InstallFinishResponse, timeout=TITLE_MANAGER_TIMEOUT
            )
        except BaseException:
            await abandon(self._connection, InstallAbortRequest(), InstallAbortResponse)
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
