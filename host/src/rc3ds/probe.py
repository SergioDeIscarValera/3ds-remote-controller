from __future__ import annotations

from dataclasses import dataclass

from rc3ds import lz4
from rc3ds.connection import Connection
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    HelloResponse,
    LogReadRequest,
    LogReadResponse,
    PixelFormat,
    ProbeStopRequest,
    ProbeStopResponse,
    ScreenshotEncoding,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
)
from rc3ds.screens import Image, pixel_size, screen_image, undo_difference

SCREENSHOT_CHUNK_SIZE = MAX_PAYLOAD


@dataclass(frozen=True, slots=True)
class Screenshot:
    top: Image
    bottom: Image
    between_frames: bool
    """False when the game did not reach its main loop in time, so a frame may be half drawn."""


class Probe:
    """The operations a game that links the probe offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        self._connection = connection
        self._client_name = client_name

    async def hello(self) -> HelloResponse:
        return await self._connection.hello(self._client_name)

    async def stop(self) -> None:
        """Makes the game leave its main loop; one the agent launched then returns to it."""
        await self._connection.request(ProbeStopRequest(), ProbeStopResponse)

    async def read_log(self, cursor: int = 0) -> LogReadResponse:
        """The game's stdout and stderr from cursor on, as much as one reply holds.

        start is later than cursor when the bytes in between were overwritten, or
        when cursor belongs to an earlier run of the game.
        """
        return await self._connection.request(LogReadRequest(cursor), LogReadResponse)

    async def screenshot(
        self, encoding: ScreenshotEncoding = ScreenshotEncoding.LZ4_DELTA
    ) -> Screenshot:
        """Both screens as they show now."""
        layout = await self._connection.request(ScreenshotRequest(encoding), ScreenshotResponse)
        if layout.encoding is not encoding:
            raise ProtocolError(f"asked for {encoding.name}, received {layout.encoding.name}")
        top_size = _screen_size(layout.top_format, layout.top_width, layout.height)
        bottom_size = _screen_size(layout.bottom_format, layout.bottom_width, layout.height)
        parts: list[bytes] = []
        await self._connection.pipeline(
            (
                ScreenshotReadRequest(offset, SCREENSHOT_CHUNK_SIZE)
                for offset in range(0, layout.size, SCREENSHOT_CHUNK_SIZE)
            ),
            ScreenshotReadResponse,
            lambda chunk: parts.append(chunk.data),
        )
        received = b"".join(parts)
        if len(received) != layout.size:
            raise ProtocolError(f"expected {layout.size} bytes, received {len(received)}")
        pixels = _decode(received, encoding, top_size + bottom_size)
        top, bottom = pixels[:top_size], pixels[top_size:]
        if encoding is ScreenshotEncoding.LZ4_DELTA:
            top = undo_difference(top, pixel_size(layout.top_format))
            bottom = undo_difference(bottom, pixel_size(layout.bottom_format))
        return Screenshot(
            screen_image(top, layout.top_format, layout.top_width, layout.height),
            screen_image(bottom, layout.bottom_format, layout.bottom_width, layout.height),
            bool(layout.between_frames),
        )


def _decode(received: bytes, encoding: ScreenshotEncoding, size: int) -> bytes:
    if encoding is ScreenshotEncoding.LZ4_DELTA:
        return lz4.decompress(received, size)
    if len(received) != size:
        raise ProtocolError(f"a screenshot of {len(received)} bytes does not match its screens")
    return received


def _screen_size(pixel_format: PixelFormat, width: int, height: int) -> int:
    return width * height * pixel_size(pixel_format)
