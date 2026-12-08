"""The agent updating itself, against a device that holds the connection a moment, as the
console does while the old build shuts down."""

import asyncio
from collections.abc import AsyncIterator

import pytest

from rc3ds import agent as agent_module
from rc3ds import discovery
from rc3ds.agent import Agent
from rc3ds.connection import Connection
from rc3ds.discovery import Console
from rc3ds.protocol.codec import Message
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    InstallBeginResponse,
    InstallChunkResponse,
    InstallFinishResponse,
    Role,
)

AGENT_TITLE_ID = 0x000400000F3D5A00
LINGER_SECONDS = 0.2


def _reply(message: Message, request_id: int) -> bytes:
    payload = message.encode()
    return (
        FrameHeader(FrameKind.RESPONSE, message.TYPE, request_id, len(payload)).encode() + payload
    )


async def _read_request(reader: asyncio.StreamReader) -> FrameHeader:
    header = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
    await reader.readexactly(header.payload_length)
    return header


@pytest.fixture
async def updating_agent() -> AsyncIterator[tuple[int, asyncio.Event]]:
    """Answers one install of four bytes with relaunching set, then lets go after a moment."""
    let_go = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        begin = await _read_request(reader)
        writer.write(_reply(InstallBeginResponse(), begin.request_id))
        chunk = await _read_request(reader)
        writer.write(_reply(InstallChunkResponse(4), chunk.request_id))
        finish = await _read_request(reader)
        writer.write(_reply(InstallFinishResponse(1, 1, 1), finish.request_id))
        await writer.drain()
        await asyncio.sleep(LINGER_SECONDS)
        let_go.set()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    yield int(server.sockets[0].getsockname()[1]), let_go
    server.close()
    await server.wait_closed()


async def test_the_new_build_is_sought_once_the_old_one_let_go(
    updating_agent: tuple[int, asyncio.Event], monkeypatch: pytest.MonkeyPatch
) -> None:
    port, let_go = updating_agent
    sought_after_letting_go: list[bool] = []

    async def wait_for(address: str, role: Role, **options: object) -> Console:
        sought_after_letting_go.append(let_go.is_set())
        return Console(address, port, role, 305, AGENT_TITLE_ID, "console")

    monkeypatch.setattr(discovery, "wait_for", wait_for)
    async with await Connection.open("127.0.0.1", port) as connection:
        report = await Agent(connection).install(b"1234", title_id=AGENT_TITLE_ID)

    assert sought_after_letting_go == [True]
    assert report.restarted_build == 305
    assert report.restart_seconds >= LINGER_SECONDS


async def test_an_agent_that_keeps_the_connection_is_reported(
    updating_agent: tuple[int, asyncio.Event], monkeypatch: pytest.MonkeyPatch
) -> None:
    port, _ = updating_agent
    monkeypatch.setattr(agent_module, "RESTART_CLOSE_TIMEOUT", LINGER_SECONDS / 4)

    async with await Connection.open("127.0.0.1", port) as connection:
        with pytest.raises(TimeoutError, match=r"kept the connection open for 0\.05 s"):
            await Agent(connection).install(b"1234", title_id=AGENT_TITLE_ID)
