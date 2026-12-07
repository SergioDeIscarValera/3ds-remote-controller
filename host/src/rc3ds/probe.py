from __future__ import annotations

from dataclasses import dataclass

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
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
)
from rc3ds.screens import Image, pixel_size, screen_image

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

    async def screenshot(self) -> Screenshot:
        """Both screens as they show now."""
        layout = await self._connection.request(ScreenshotRequest(), ScreenshotResponse)
        top_size = _screen_size(layout.top_format, layout.top_width, layout.height)
        bottom_size = _screen_size(layout.bottom_format, layout.bottom_width, layout.height)
        if layout.size != top_size + bottom_size:
            raise ProtocolError(f"a screenshot of {layout.size} bytes does not match its screens")
        parts: list[bytes] = []
        await self._connection.pipeline(
            (
                ScreenshotReadRequest(offset, SCREENSHOT_CHUNK_SIZE)
                for offset in range(0, layout.size, SCREENSHOT_CHUNK_SIZE)
            ),
            ScreenshotReadResponse,
            lambda chunk: parts.append(chunk.data),
        )
        pixels = b"".join(parts)
        if len(pixels) != layout.size:
            raise ProtocolError(f"expected {layout.size} bytes of pixels, received {len(pixels)}")
        return Screenshot(
            screen_image(pixels[:top_size], layout.top_format, layout.top_width, layout.height),
            screen_image(
                pixels[top_size:],
                layout.bottom_format,
                layout.bottom_width,
                layout.height,
            ),
            bool(layout.between_frames),
        )


def _screen_size(pixel_format: PixelFormat, width: int, height: int) -> int:
    return width * height * pixel_size(pixel_format)
