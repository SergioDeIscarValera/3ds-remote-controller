"""Pairing with a console: the exchange in docs/architecture.md and the keys it leaves.

The host commits to its X25519 key before it sees the console's, so a man in the middle
cannot choose keys that give both sides the same six-digit code. The person compares the
code on both screens and accepts on both.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.messages import (
    ErrorCode,
    PairBeginRequest,
    PairBeginResponse,
    PairFinishRequest,
    PairFinishResponse,
)

PUBLIC_KEY_SIZE = 32
KEY_SIZE = 32
ID_SIZE = 16
CONSOLE_ID_SIZE = 16
CODE_MODULUS = 1_000_000
CODE_BYTES = 8
ANSWER_SECONDS = 60.0
"""How long the console waits for the person to press A or B."""
FINISH_TIMEOUT = ANSWER_SECONDS + 15.0
STORE_NAME = "pairings.json"
_PRIVATE_FILE = 0o600
_PRIVATE_DIRECTORY = 0o700


class PairingError(Exception):
    """The pairing did not happen; nothing was kept."""


def commitment(host_public: bytes) -> bytes:
    return hashlib.blake2b(b"rc3ds pair commitment" + host_public, digest_size=32).digest()


def code(host_public: bytes, console_public: bytes) -> int:
    digest = hashlib.blake2b(b"rc3ds pair code" + host_public + console_public, digest_size=32)
    return int.from_bytes(digest.digest()[:CODE_BYTES], "little") % CODE_MODULUS


def format_code(value: int) -> str:
    return f"{value // 1000:03d} {value % 1000:03d}"


def derive(shared: bytes, host_public: bytes, console_public: bytes) -> tuple[bytes, bytes]:
    """Returns the pairing key and id both sides keep."""
    key = hashlib.blake2b(
        b"rc3ds pair key" + host_public + console_public, digest_size=KEY_SIZE, key=shared
    ).digest()
    pairing_id = hashlib.blake2b(b"rc3ds pair id" + key, digest_size=ID_SIZE).digest()
    return key, pairing_id


def public_bytes(secret: X25519PrivateKey) -> bytes:
    return secret.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


@dataclass(frozen=True, slots=True)
class Pairing:
    console_id: str
    pairing_id: str
    key: str
    address: str
    name: str
    paired_at: str


Confirm = Callable[[str], Awaitable[bool]]
"""Shows the code to the person and returns whether the console shows the same."""


async def pair(
    connection: Connection, host_name: str, confirm: Confirm, *, address: str, name: str
) -> Pairing:
    secret = X25519PrivateKey.generate()
    host_public = public_bytes(secret)
    begun = await connection.request(
        PairBeginRequest(host_name, commitment(host_public)), PairBeginResponse
    )
    console_public = begun.console_public
    if len(console_public) != PUBLIC_KEY_SIZE:
        raise PairingError(f"the console sent a {len(console_public)}-byte key, not 32")
    try:
        shared = secret.exchange(X25519PublicKey.from_public_bytes(console_public))
    except ValueError:
        raise PairingError("the console sent a key that gives no shared secret") from None

    finishing = connection.post(
        PairFinishRequest(host_public), PairFinishResponse, timeout=FINISH_TIMEOUT
    )
    same = await confirm(format_code(code(host_public, console_public)))
    if not same:
        finishing.cancel()
        await asyncio.gather(finishing, return_exceptions=True)
        raise PairingError("the codes differ, so nothing was kept; someone may be in between")
    try:
        finished = await finishing
    except RemoteError as error:
        if error.code is ErrorCode.PAIRING_DECLINED:
            raise PairingError("the console declined: B was pressed or nobody answered") from None
        raise
    if len(finished.console_id) != CONSOLE_ID_SIZE:
        raise PairingError(f"the console sent a {len(finished.console_id)}-byte id, not 16")

    key, pairing_id = derive(shared, host_public, console_public)
    return Pairing(
        console_id=finished.console_id.hex(),
        pairing_id=pairing_id.hex(),
        key=key.hex(),
        address=address,
        name=name,
        paired_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )


def default_store_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "rc3ds" / STORE_NAME


class PairingStore:
    """The consoles this host is paired with, by console id, in a file only its owner reads."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = default_store_path() if path is None else path

    def load(self) -> dict[str, Pairing]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            records = json.loads(text)
            return {console_id: Pairing(**record) for console_id, record in records.items()}
        except (ValueError, TypeError, AttributeError) as error:
            raise PairingError(f"{self.path} does not hold pairings: {error}") from None

    def keep(self, pairing: Pairing) -> None:
        pairings = self.load()
        pairings[pairing.console_id] = pairing
        self._write(pairings)

    def forget(self, console_id: str) -> Pairing | None:
        pairings = self.load()
        forgotten = pairings.pop(console_id, None)
        if forgotten is not None:
            self._write(pairings)
        return forgotten

    def forget_all(self) -> int:
        count = len(self.load())
        self.path.unlink(missing_ok=True)
        return count

    def _write(self, pairings: dict[str, Pairing]) -> None:
        self.path.parent.mkdir(mode=_PRIVATE_DIRECTORY, parents=True, exist_ok=True)
        text = json.dumps({key: asdict(value) for key, value in pairings.items()}, indent=2)
        descriptor, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".pairings-")
        try:
            os.fchmod(descriptor, _PRIVATE_FILE)
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(text + "\n")
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
