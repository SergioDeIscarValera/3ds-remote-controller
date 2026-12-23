import asyncio
import gc
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import ClassVar

import pytest

from rc3ds import session
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.protocol.codec import Field, Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    ErrorCode,
    ErrorResponse,
    HelloRequest,
    HelloResponse,
    PingRequest,
    PingResponse,
    Role,
)

Script = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]
StubFactory = Callable[[Script], Awaitable[int]]


class UnknownRequest(Message):
    TYPE: ClassVar[int] = 999
    FIELDS: ClassVar[tuple[Field, ...]] = ()


def response_frame(message: Message, request_id: int, message_type: int | None = None) -> bytes:
    payload = message.encode()
    header = FrameHeader(
        FrameKind.RESPONSE,
        message.TYPE if message_type is None else message_type,
        request_id,
        len(payload),
    )
    return header.encode() + payload


@pytest.fixture
async def connection(simulator_port: int) -> AsyncIterator[Connection]:
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as opened:
        yield opened


@pytest.fixture
async def stub_device() -> AsyncIterator[StubFactory]:
    servers: list[asyncio.Server] = []

    async def start(script: Script) -> int:
        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                await script(reader, writer)
            finally:
                writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        servers.append(server)
        return int(server.sockets[0].getsockname()[1])

    yield start
    for server in servers:
        server.close()
        await server.wait_closed()


async def test_hello_returns_the_identity(connection: Connection) -> None:
    hello = await connection.request(HelloRequest(client="test"), HelloResponse)

    assert hello.role is Role.AGENT


async def test_ping_returns_the_token(connection: Connection) -> None:
    pong = await connection.request(PingRequest(token=77), PingResponse)

    assert pong.token == 77


async def test_concurrent_requests_each_get_their_own_reply(connection: Connection) -> None:
    pongs = await asyncio.gather(
        *(connection.request(PingRequest(token=token), PingResponse) for token in range(200))
    )

    assert [pong.token for pong in pongs] == list(range(200))


async def test_a_refused_request_raises_and_the_connection_stays_usable(
    connection: Connection,
) -> None:
    with pytest.raises(RemoteError) as refused:
        await connection.request(UnknownRequest(), PingResponse)

    assert refused.value.code is ErrorCode.UNKNOWN_TYPE
    assert refused.value.platform_result == 0
    assert (await connection.request(PingRequest(token=1), PingResponse)).token == 1


async def test_requests_fail_when_the_device_goes_away(
    simulator_process: subprocess.Popen[str], connection: Connection
) -> None:
    simulator_process.kill()

    with pytest.raises(ConnectionLostError):
        await connection.request(PingRequest(token=1), PingResponse)
    with pytest.raises(ConnectionLostError):
        await connection.request(PingRequest(token=2), PingResponse)


async def test_opening_fails_when_nothing_listens() -> None:
    with pytest.raises(ConnectionRefusedError):
        await Connection.open("127.0.0.1", 1)


async def test_a_silent_device_times_out_and_later_requests_still_work(
    stub_device: StubFactory,
) -> None:
    async def answer_only_the_second_request(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readexactly(HEADER_SIZE + 4)
        second = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
        await reader.readexactly(second.payload_length)
        writer.write(response_frame(PingResponse(token=2), second.request_id))
        await writer.drain()
        await reader.read()

    port = await stub_device(answer_only_the_second_request)
    async with await Connection.open("127.0.0.1", port) as opened:
        with pytest.raises(TimeoutError, match=r"no reply to PingRequest within 0\.05 s"):
            await opened.request(PingRequest(token=1), PingResponse, timeout=0.05)

        assert (await opened.request(PingRequest(token=2), PingResponse)).token == 2


async def test_nobody_hears_of_a_reply_that_was_given_up(
    connection: Connection, caplog: pytest.LogCaptureFixture
) -> None:
    given_up = connection.post(PingRequest(token=1), PingResponse)
    given_up.cancel()
    with pytest.raises(asyncio.CancelledError):
        await given_up
    await connection.close()
    gc.collect()

    assert caplog.text == ""


async def test_a_refusal_before_closing_is_what_the_caller_sees(stub_device: StubFactory) -> None:
    async def refuse_the_version(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readexactly(HEADER_SIZE)
        refusal = ErrorResponse(ErrorCode.UNSUPPORTED_VERSION, 0, "protocol version mismatch")
        writer.write(response_frame(refusal, request_id=0))
        await writer.drain()

    port = await stub_device(refuse_the_version)
    async with await Connection.open("127.0.0.1", port) as opened:
        with pytest.raises(RemoteError) as refused:
            await opened.request(PingRequest(token=1), PingResponse)

    assert refused.value.code is ErrorCode.UNSUPPORTED_VERSION


async def test_a_reply_of_the_wrong_type_is_a_protocol_error(stub_device: StubFactory) -> None:
    async def answer_with_another_type(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        request = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
        await reader.readexactly(request.payload_length)
        writer.write(response_frame(PingResponse(token=1), request.request_id, message_type=50))
        await writer.drain()
        await reader.read()

    port = await stub_device(answer_with_another_type)
    async with await Connection.open("127.0.0.1", port) as opened:
        with pytest.raises(ProtocolError, match="type 50"):
            await opened.request(PingRequest(token=1), PingResponse)


async def test_bytes_that_are_not_the_protocol_end_the_connection(stub_device: StubFactory) -> None:
    async def talk_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readexactly(HEADER_SIZE)
        writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        await writer.drain()

    port = await stub_device(talk_http)
    async with await Connection.open("127.0.0.1", port) as opened:
        with pytest.raises(ProtocolError):
            await opened.request(PingRequest(token=1), PingResponse)
