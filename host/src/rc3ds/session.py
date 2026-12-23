"""Sealed sessions with a paired console, as docs/architecture.md specifies.

After hello, the client and the console prove the pairing key to each other with fresh
nonces and derive one key per direction. Every later frame is sealed with ChaCha20-Poly1305
under its sequence number, its header authenticated.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from dataclasses import dataclass
from enum import Enum

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from rc3ds import sharing, usage
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.pairing import PairingError, PairingStore
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import (
    ErrorCode,
    HelloResponse,
    SessionBeginRequest,
    SessionBeginResponse,
    SessionProofRequest,
    SessionProofResponse,
)

NONCE_SIZE = 16
PROOF_SIZE = 32
_SEQUENCE_PREFIX = bytes(4)
_SECONDS_UNTIL_ANOTHER_LOOK = 0.25


class Side(Enum):
    CLIENT = "client"
    CONSOLE = "console"

    @property
    def other(self) -> Side:
        return Side.CONSOLE if self is Side.CLIENT else Side.CLIENT


_PROOF_LABELS = {Side.CLIENT: b"rc3ds client proof", Side.CONSOLE: b"rc3ds console proof"}
_KEY_LABELS = {Side.CLIENT: b"rc3ds client to console", Side.CONSOLE: b"rc3ds console to client"}


class NotPairedError(PairingError):
    """The console does not know this host, or this host does not know the console."""


class UnauthenticatedFrameError(ProtocolError):
    """A frame was altered, replayed or reordered, or came from someone without the key."""


@dataclass(frozen=True, slots=True)
class Secrets:
    key: bytes
    pairing_id: bytes
    client_nonce: bytes
    console_nonce: bytes

    def hash(self, label: bytes) -> bytes:
        message = label + self.pairing_id + self.client_nonce + self.console_nonce
        return hashlib.blake2b(message, digest_size=32, key=self.key).digest()

    def proof(self, side: Side) -> bytes:
        return self.hash(_PROOF_LABELS[side])


def _nonce(sequence: int) -> bytes:
    return _SEQUENCE_PREFIX + sequence.to_bytes(8, "little")


class Session:
    """One side's keys and sequence numbers."""

    def __init__(self, secrets: Secrets, side: Side) -> None:
        self._sending = ChaCha20Poly1305(secrets.hash(_KEY_LABELS[side]))
        self._receiving = ChaCha20Poly1305(secrets.hash(_KEY_LABELS[side.other]))
        self.sent = 0
        self.received = 0

    def seal(self, header: bytes, payload: bytes) -> bytes:
        """Seals a payload whose encoded header already counts the tag."""
        sealed = self._sending.encrypt(_nonce(self.sent), payload, header)
        self.sent += 1
        return sealed

    def open(self, header: bytes, sealed: bytes) -> bytes:
        try:
            payload = self._receiving.decrypt(_nonce(self.received), sealed, header)
        except InvalidTag:
            raise UnauthenticatedFrameError(
                "a frame from the console did not authenticate; the connection is closed"
            ) from None
        self.received += 1
        return payload


async def connect(
    host: str, port: int, client: str, store: PairingStore | None = None
) -> Connection:
    """Opens a connection sealed with this host's pairing, or goes through a program of this
    user that has one and shares it, also one that has it first while this one waits. It leaves
    word of it, and lets nobody change a console that another project has reserved."""
    try:
        connection = await _reach(host, port, client, store)
    except TimeoutError as error:
        raise TimeoutError(f"{error}{usage.who_has(host, port)}") from None
    usage.watch(connection, host)
    return connection


async def _reach(host: str, port: int, client: str, store: PairingStore | None) -> Connection:
    shared = await _through_another(host, port, client)
    if shared is not None:
        return shared
    direct = asyncio.create_task(_directly(host, port, client, store))
    try:
        while not (await asyncio.wait({direct}, timeout=_SECONDS_UNTIL_ANOTHER_LOOK))[0]:
            shared = await _through_another(host, port, client)
            if shared is not None:
                return shared
        return await direct
    finally:
        direct.cancel()
        await asyncio.wait({direct})


async def _through_another(host: str, port: int, client: str) -> Connection | None:
    shared = await sharing.join(host, port)
    if shared is None:
        return None
    try:
        await shared.hello(client)
    except (ConnectionLostError, TimeoutError):
        await shared.close()
        return None
    return shared


async def _directly(host: str, port: int, client: str, store: PairingStore | None) -> Connection:
    connection = await Connection.open(host, port)
    try:
        await begin(connection, client, store)
    except BaseException:
        await connection.close()
        raise
    return connection


async def begin(
    connection: Connection, client: str, store: PairingStore | None = None
) -> HelloResponse:
    """Says hello, proves this host's pairing and seals the connection from then on."""
    hello = await connection.hello(client)
    console_id = hello.console_id.hex()
    paired = (PairingStore() if store is None else store).load().get(console_id)
    if paired is None:
        named = f"console {console_id}" if console_id else "this console"
        raise NotPairedError(f"this host is not paired with {named}: run rc3ds pair")

    client_nonce = os.urandom(NONCE_SIZE)
    pairing_id = bytes.fromhex(paired.pairing_id)
    try:
        begun = await connection.request(
            SessionBeginRequest(pairing_id, client_nonce), SessionBeginResponse
        )
    except RemoteError as error:
        if error.code is ErrorCode.NOT_PAIRED:
            raise NotPairedError(
                f"console {console_id} no longer knows this host: run rc3ds pair"
            ) from None
        raise
    if len(begun.console_nonce) != NONCE_SIZE:
        raise ProtocolError(f"the console sent a {len(begun.console_nonce)}-byte nonce, not 16")
    secrets = Secrets(bytes.fromhex(paired.key), pairing_id, client_nonce, begun.console_nonce)
    if not hmac.compare_digest(begun.proof, secrets.proof(Side.CONSOLE)):
        raise NotPairedError(
            f"the device at {connection.peer_address} could not prove the key of console "
            f"{console_id}: it is not the console this host paired with"
        )
    await connection.request(SessionProofRequest(secrets.proof(Side.CLIENT)), SessionProofResponse)
    connection.seal_with(Session(secrets, Side.CLIENT))
    return hello
