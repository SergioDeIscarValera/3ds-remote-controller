"""Writes the seed inputs for the fuzz targets.

usage: uv run --project host python device/core/fuzz/seeds.py
"""

from pathlib import Path

from rc3ds.protocol.frame import FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    DirectoryEntry,
    DirectoryListResponse,
    DiscoverRequest,
    DiscoverResponse,
    EntryKind,
    ErrorCode,
    ErrorResponse,
    HelloRequest,
    HelloResponse,
    PingRequest,
    Role,
)

CORPUS = Path(__file__).resolve().parent / "corpus"
ECHO_TYPE = 100
UNKNOWN_TYPE = 999


def frame(
    message_type: int, request_id: int, payload: bytes, kind: FrameKind = FrameKind.REQUEST
) -> bytes:
    return FrameHeader(kind, message_type, request_id, len(payload)).encode() + payload


def seeds() -> dict[str, bytes]:
    hello = HelloRequest(client="fuzz").encode()
    ping = PingRequest(token=0x01020304).encode()
    return {
        "server/hello": frame(HelloRequest.TYPE, 1, hello),
        "server/ping": frame(PingRequest.TYPE, 2, ping),
        "server/echo": frame(ECHO_TYPE, 3, b"echo me"),
        "server/unknown": frame(UNKNOWN_TYPE, 4, b""),
        "server/pipelined": frame(HelloRequest.TYPE, 1, hello)
        + frame(PingRequest.TYPE, 2, ping)
        + frame(ECHO_TYPE, 3, b"x" * 40),
        "server/response": frame(PingRequest.TYPE, 5, ping, FrameKind.RESPONSE),
        "message/hello_request": hello,
        "message/hello_response": HelloResponse(Role.PROBE, 42, 0x000400000F3D5000, 5).encode(),
        "message/ping": ping,
        "message/error": ErrorResponse(ErrorCode.UNKNOWN_TYPE, 0, "no handler").encode(),
        "message/discover": DiscoverResponse(
            Role.AGENT, 85, 0x000400000F3D5A00, 33300, "3DS XL"
        ).encode(),
        "message/directory_list": DirectoryListResponse(
            0,
            (
                DirectoryEntry(EntryKind.DIRECTORY, 0, "3ds"),
                DirectoryEntry(EntryKind.FILE, 1234, "boot.firm"),
            ),
        ).encode(),
        "path/nested": b"/3ds/game/save.bin",
        "path/root": b"/",
        "path/dot-dot": b"/a/../b",
        "discovery/request": frame(DiscoverRequest.TYPE, 7, b""),
        "discovery/ping": frame(PingRequest.TYPE, 7, b""),
    }


def main() -> None:
    for name, data in seeds().items():
        path = CORPUS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print(f"wrote {len(seeds())} seeds under {CORPUS}")


if __name__ == "__main__":
    main()
