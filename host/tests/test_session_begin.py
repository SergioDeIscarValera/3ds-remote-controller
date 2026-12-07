"""The host beginning a session with a console played by Python, sealing with rc3ds.session."""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from rc3ds import session
from rc3ds.connection import Connection
from rc3ds.pairing import Pairing, PairingStore
from rc3ds.protocol.codec import Message
from rc3ds.protocol.frame import HEADER_SIZE, TAG_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    ErrorCode,
    ErrorResponse,
    HelloRequest,
    HelloResponse,
    PingRequest,
    PingResponse,
    Role,
    SessionBeginRequest,
    SessionBeginResponse,
    SessionProofRequest,
    SessionProofResponse,
)
from rc3ds.session import NotPairedError, Secrets, Session, Side, UnauthenticatedFrameError

CONSOLE_ID = bytes.fromhex("ad6e33752b2703dbe97c0fe12fd134a4")
KEY = os.urandom(32)
PAIRING_ID = os.urandom(16)


@dataclass
class FakeConsole:
    """Knows one pairing and answers hello, the session's requests and ping."""

    knows_the_host: bool = True
    proves_the_key: bool = True
    tampers_after: int | None = None
    sealed_pings: list[int] = field(default_factory=list)
    requests: list[int] = field(default_factory=list)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sealing: Session | None = None
        secrets: Secrets | None = None
        try:
            while True:
                encoded = await reader.readexactly(HEADER_SIZE)
                header = FrameHeader.decode(encoded)
                payload = await reader.readexactly(header.payload_length)
                if sealing is not None:
                    payload = sealing.open(encoded, payload)
                self.requests.append(header.type)
                reply, secrets = self._answer(header.type, payload, secrets)
                writer.write(self._frame(header, reply, sealing))
                if isinstance(reply, SessionProofResponse) and secrets is not None:
                    sealing = Session(secrets, Side.CONSOLE)
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()

    def _answer(
        self, message_type: int, payload: bytes, secrets: Secrets | None
    ) -> tuple[Message, Secrets | None]:
        if message_type == HelloRequest.TYPE:
            return HelloResponse(Role.AGENT, 1, 0x000400000F3D5A00, 0, CONSOLE_ID), secrets
        if message_type == SessionBeginRequest.TYPE:
            begin = SessionBeginRequest.decode(payload)
            if not self.knows_the_host or begin.pairing_id != PAIRING_ID:
                return ErrorResponse(ErrorCode.NOT_PAIRED, 0, "unknown"), None
            made = Secrets(KEY, PAIRING_ID, begin.client_nonce, os.urandom(16))
            proof = made.proof(Side.CONSOLE) if self.proves_the_key else bytes(32)
            return SessionBeginResponse(made.console_nonce, proof), made
        if message_type == SessionProofRequest.TYPE:
            assert secrets is not None
            assert SessionProofRequest.decode(payload).proof == secrets.proof(Side.CLIENT)
            return SessionProofResponse(), secrets
        ping = PingRequest.decode(payload)
        self.sealed_pings.append(ping.token)
        return PingResponse(ping.token), secrets

    def _frame(self, request: FrameHeader, reply: Message, sealing: Session | None) -> bytes:
        payload = reply.encode()
        overhead = TAG_SIZE if sealing is not None else 0
        header = FrameHeader(
            FrameKind.RESPONSE, reply.TYPE, request.request_id, len(payload) + overhead
        )
        encoded = header.encode()
        if sealing is None:
            return encoded + payload
        sealed = bytearray(sealing.seal(encoded, payload))
        if self.tampers_after is not None and sealing.sent > self.tampers_after:
            sealed[0] ^= 1
        return encoded + bytes(sealed)


@pytest.fixture
def store(tmp_path: Path) -> PairingStore:
    paired = PairingStore(tmp_path / "pairings.json")
    paired.keep(
        Pairing(CONSOLE_ID.hex(), PAIRING_ID.hex(), KEY.hex(), "127.0.0.1", "fake", "today")
    )
    return paired


@pytest.fixture
def console() -> FakeConsole:
    return FakeConsole()


@pytest.fixture
async def connection(console: FakeConsole) -> AsyncIterator[Connection]:
    server = await asyncio.start_server(console.serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with await Connection.open("127.0.0.1", port) as opened:
        yield opened
    server.close()
    await server.wait_closed()


async def test_a_paired_host_seals_every_request_after_the_proofs(
    connection: Connection, console: FakeConsole, store: PairingStore
) -> None:
    hello = await session.begin(connection, "test", store)

    assert hello.console_id == CONSOLE_ID
    assert connection.sealed
    assert (await connection.request(PingRequest(7), PingResponse)).token == 7
    assert (await connection.request(PingRequest(8), PingResponse)).token == 8
    assert console.sealed_pings == [7, 8]


async def test_a_host_without_the_pairing_stops_before_asking(
    connection: Connection, console: FakeConsole, tmp_path: Path
) -> None:
    with pytest.raises(NotPairedError, match=f"not paired with console {CONSOLE_ID.hex()}"):
        await session.begin(connection, "test", PairingStore(tmp_path / "none.json"))

    assert console.requests == [HelloRequest.TYPE]
    assert not connection.sealed


@pytest.mark.parametrize("console", [FakeConsole(knows_the_host=False)])
async def test_a_console_that_forgot_the_host_says_so(
    connection: Connection, store: PairingStore
) -> None:
    with pytest.raises(NotPairedError, match="no longer knows this host"):
        await session.begin(connection, "test", store)


@pytest.mark.parametrize("console", [FakeConsole(proves_the_key=False)])
async def test_a_device_that_cannot_prove_the_key_is_not_trusted(
    connection: Connection, console: FakeConsole, store: PairingStore
) -> None:
    with pytest.raises(NotPairedError, match="could not prove the key"):
        await session.begin(connection, "test", store)

    assert SessionProofRequest.TYPE not in console.requests
    assert not connection.sealed


@pytest.mark.parametrize("console", [FakeConsole(tampers_after=1)])
async def test_a_reply_altered_on_the_way_ends_the_connection(
    connection: Connection, store: PairingStore
) -> None:
    await session.begin(connection, "test", store)
    assert (await connection.request(PingRequest(1), PingResponse)).token == 1

    with pytest.raises(UnauthenticatedFrameError, match="did not authenticate"):
        await connection.request(PingRequest(2), PingResponse)
