from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

from rc3ds.protocol.errors import (
    BadFlagsError,
    BadMagicError,
    PayloadTooLargeError,
    UnsupportedVersionError,
)

PROTOCOL_VERSION = 1
MAX_PAYLOAD = 65536
TAG_SIZE = 16
MAX_WIRE_PAYLOAD = MAX_PAYLOAD + TAG_SIZE
"""A sealed frame carries a message of up to MAX_PAYLOAD bytes and its tag."""

_MAGIC = b"RC3D"
_LAYOUT = struct.Struct("<4sBBHII")
_KIND_MASK = 0x03
_MORE_FOLLOWS_FLAG = 0x04
_KNOWN_FLAGS = _KIND_MASK | _MORE_FOLLOWS_FLAG
_MAX_TYPE = 0xFFFF
_MAX_REQUEST_ID = 0xFFFFFFFF

HEADER_SIZE = _LAYOUT.size


class FrameKind(IntEnum):
    REQUEST = 0
    RESPONSE = 1
    EVENT = 2


@dataclass(frozen=True, slots=True)
class FrameHeader:
    kind: FrameKind
    type: int
    request_id: int
    payload_length: int
    more_follows: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.type <= _MAX_TYPE:
            raise ValueError(f"message type {self.type} does not fit in 16 bits")
        if not 0 <= self.request_id <= _MAX_REQUEST_ID:
            raise ValueError(f"request id {self.request_id} does not fit in 32 bits")
        if not 0 <= self.payload_length <= MAX_WIRE_PAYLOAD:
            raise ValueError(f"payload length {self.payload_length} exceeds {MAX_WIRE_PAYLOAD}")

    def encode(self) -> bytes:
        flags = self.kind | (_MORE_FOLLOWS_FLAG if self.more_follows else 0)
        return _LAYOUT.pack(
            _MAGIC, PROTOCOL_VERSION, flags, self.type, self.request_id, self.payload_length
        )

    @classmethod
    def decode(cls, data: bytes) -> FrameHeader:
        magic, version, flags, message_type, request_id, payload_length = _LAYOUT.unpack(data)
        if magic != _MAGIC:
            raise BadMagicError(f"expected {_MAGIC!r}, got {magic!r}")
        if version != PROTOCOL_VERSION:
            raise UnsupportedVersionError(f"peer speaks version {version}, not {PROTOCOL_VERSION}")
        kind = flags & _KIND_MASK
        if flags & ~_KNOWN_FLAGS or kind > FrameKind.EVENT:
            raise BadFlagsError(f"flags 0x{flags:02x}")
        if payload_length > MAX_WIRE_PAYLOAD:
            raise PayloadTooLargeError(f"{payload_length} bytes, limit {MAX_WIRE_PAYLOAD}")
        return cls(
            kind=FrameKind(kind),
            type=message_type,
            request_id=request_id,
            payload_length=payload_length,
            more_follows=bool(flags & _MORE_FOLLOWS_FLAG),
        )
