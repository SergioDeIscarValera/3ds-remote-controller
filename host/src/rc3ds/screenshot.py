"""Reads both screens from whichever side answers: a game's probe or the agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from rc3ds import lz4
from rc3ds.connection import Connection
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    PixelFormat,
    ScreenshotEncoding,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
)
from rc3ds.screens import Image, pixel_size, screen_image, stack, undo_difference

SCREENSHOT_CHUNK_SIZE = MAX_PAYLOAD

Screen = Literal["both", "top", "bottom"]


@dataclass(frozen=True, slots=True)
class Screenshot:
    top: Image
    bottom: Image
    between_frames: bool
    """False when the game did not reach its main loop in time, so a frame may be half drawn."""

    def image(self, screen: Screen) -> Image:
        """One screen, or both with the bottom one centred below the top one."""
        if screen == "top":
            return self.top
        if screen == "bottom":
            return self.bottom
        return stack(self.top, self.bottom)


async def take(
    connection: Connection, encoding: ScreenshotEncoding = ScreenshotEncoding.LZ4_DELTA
) -> Screenshot:
    """Both screens as they show now."""
    layout = await connection.request(ScreenshotRequest(encoding), ScreenshotResponse)
    if layout.encoding is not encoding:
        raise ProtocolError(f"asked for {encoding.name}, received {layout.encoding.name}")
    top_size = _screen_size(layout.top_format, layout.top_width, layout.height)
    bottom_size = _screen_size(layout.bottom_format, layout.bottom_width, layout.height)
    parts: list[bytes] = []
    await connection.pipeline(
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
