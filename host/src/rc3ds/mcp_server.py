"""MCP server that lets AI agents drive a 3DS through the resident agent."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from rc3ds import cia, discovery
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.device import luma_version, model_name
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import DEFAULT_PORT

CLIENT_NAME = "rc3ds-mcp"
INSTRUCTIONS = """\
Drives a Nintendo 3DS that runs the RC3DS Agent app, over the local network.
Consoles are found automatically; pass host only to choose among several.
Build a .cia on this machine, then install_title with launch=true to run it.
A console that cannot be found usually has the agent app closed or is asleep."""

Host = Annotated[
    str | None,
    Field(
        description="console address, optionally with :port; "
        f"omit to use ${discovery.HOST_VARIABLE} or the first console discovered"
    ),
]
TitleId = Annotated[
    str,
    Field(
        description="title id in hexadecimal, such as 000400000F3D5A00",
        pattern=r"^(0x)?[0-9A-Fa-f]{1,16}$",
    ),
]


class ConsoleCard(BaseModel):
    model_config = ConfigDict(frozen=True)

    address: str
    port: int
    name: str
    role: str
    build: int
    title_id: str


class ConsoleInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    address: str
    agent_build: int
    agent_title_id: str
    model: str
    system_version: str
    luma_version: str
    battery_percent: int
    charging: bool
    wifi_strength: int
    sd_free_bytes: int
    sd_total_bytes: int


class InstallResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    title_id: str
    size_bytes: int
    seconds: float
    write_ms: int
    finish_ms: int
    launched: bool


server: MCPServer[Any] = MCPServer("rc3ds", instructions=INSTRUCTIONS, version=version("rc3ds"))


def _hex(title_id: int) -> str:
    return f"{title_id:016X}"


def _split(host: str) -> tuple[str, int]:
    address, separator, port = host.rpartition(":")
    if separator and port.isdigit():
        return address, int(port)
    return host, DEFAULT_PORT


async def _address(host: str | None) -> tuple[str, int]:
    chosen = host or os.environ.get(discovery.HOST_VARIABLE)
    if chosen:
        return _split(chosen)
    consoles = await discovery.discover(first_only=True)
    if not consoles:
        raise ToolError(
            "no console found on the local network: the RC3DS Agent app must be open "
            "and the console on the same network"
        )
    return consoles[0].address, consoles[0].port


@asynccontextmanager
async def _agent(host: str | None) -> AsyncIterator[tuple[str, Agent]]:
    address, port = await _address(host)
    try:
        async with await Connection.open(address, port) as connection:
            yield address, Agent(connection, client_name=CLIENT_NAME)
    except (RemoteError, ConnectionLostError, ProtocolError, OSError) as error:
        raise ToolError(f"{address}: {error or type(error).__name__}") from error


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def discover_consoles(
    timeout: Annotated[float, Field(gt=0, le=30, description="seconds to listen")] = (
        discovery.DEFAULT_TIMEOUT
    ),
) -> list[ConsoleCard]:
    """List the consoles running the agent on the local network."""
    return [
        ConsoleCard(
            address=console.address,
            port=console.port,
            name=console.name,
            role=console.role.name.lower(),
            build=console.build,
            title_id=_hex(console.title_id),
        )
        for console in await discovery.discover(timeout)
    ]


@server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
async def console_info(host: Host = None) -> ConsoleInfo:
    """Report the console model, firmware, battery, Wi-Fi, SD space and agent build."""
    async with _agent(host) as (address, agent):
        hello = await agent.hello()
        info = await agent.device_info()
    return ConsoleInfo(
        address=address,
        agent_build=hello.build,
        agent_title_id=_hex(hello.title_id),
        model=model_name(info.model),
        system_version=info.system_version,
        luma_version=luma_version(info.luma_version),
        battery_percent=info.battery_percent,
        charging=bool(info.is_charging),
        wifi_strength=info.wifi_strength,
        sd_free_bytes=info.sd_free_bytes,
        sd_total_bytes=info.sd_total_bytes,
    )


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True))
async def install_title(
    cia_path: Annotated[str, Field(description="path of a .cia file on this machine")],
    ctx: Context,
    launch: Annotated[bool, Field(description="start the title once installed")] = False,
    host: Host = None,
) -> InstallResult:
    """Install a CIA on the console, replacing any installed title with the same id."""
    try:
        data = Path(cia_path).expanduser().read_bytes()
        identifier = cia.title_id(data)
    except (OSError, cia.CiaError) as error:
        raise ToolError(f"{cia_path}: {error}") from error

    reports: set[asyncio.Task[None]] = set()

    def report(sent: int, total: int) -> None:
        progress: Coroutine[Any, Any, None] = ctx.report_progress(sent, total)
        reports.add(asyncio.ensure_future(progress))

    async with _agent(host) as (_, agent):
        installed = await agent.install(data, report)
        if launch:
            await agent.launch(identifier)
    await asyncio.gather(*reports)
    return InstallResult(
        title_id=_hex(identifier),
        size_bytes=installed.size,
        seconds=round(installed.elapsed_seconds, 2),
        write_ms=installed.write_ms,
        finish_ms=installed.finish_ms,
        launched=launch,
    )


@server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
async def launch_title(title_id: TitleId, host: Host = None) -> str:
    """Start an installed title. The agent closes, so later calls fail until it returns."""
    async with _agent(host) as (_, agent):
        await agent.launch(int(title_id, 16))
    return f"launched {int(title_id, 16):016X}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
async def delete_title(title_id: TitleId, host: Host = None) -> str:
    """Delete an installed title from the SD card."""
    async with _agent(host) as (_, agent):
        await agent.delete(int(title_id, 16))
    return f"deleted {int(title_id, 16):016X}"


def main() -> None:
    server.run()
