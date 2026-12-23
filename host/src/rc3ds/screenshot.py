"""Reads both screens from whichever side answers: a game's probe or the agent."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

from rc3ds import lz4
from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    ErrorCode,
    PixelFormat,
    ScreenChangesRequest,
    ScreenChangesResponse,
    ScreenshotEncoding,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
)
from rc3ds.screens import Image, pixel_size, screen_image, stack, undo_difference

SCREENSHOT_CHUNK_SIZE = MAX_PAYLOAD
STRIPE_WIDTH = 8
_NO_PICTURE = 0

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


@dataclass(frozen=True, slots=True)
class _Layout:
    """How a screen is stored: column by column, each from the bottom up."""

    pixel_format: PixelFormat
    width: int
    height: int

    @property
    def stripe_size(self) -> int:
        return STRIPE_WIDTH * self.height * pixel_size(self.pixel_format)

    @property
    def stripes(self) -> int:
        return -(-self.width // STRIPE_WIDTH)

    @property
    def size(self) -> int:
        return self.width * self.height * pixel_size(self.pixel_format)

    def image(self, pixels: bytes) -> Image:
        return screen_image(pixels, self.pixel_format, self.width, self.height)


@dataclass(frozen=True, slots=True)
class Negative:
    """A picture as it came: what changed since the one before, and the block that holds it."""

    changes: ScreenChangesResponse
    block: bytes


class Mirror:
    """What both screens of a console show, of which it asks only for what changed."""

    def __init__(self) -> None:
        self._picture = _NO_PICTURE
        self._layouts: tuple[_Layout, ...] = ()
        self._pixels: tuple[bytearray, ...] = ()
        self._images: list[Image] = []

    async def look(self, connection: Connection) -> Screenshot:
        """Both screens as they show now."""
        try:
            return self.develop(await self.take(connection))
        except RemoteError as error:
            if error.code is not ErrorCode.UNKNOWN_TYPE:
                raise
            return await take_whole(connection)

    async def take(
        self, connection: Connection, *, then: Callable[[], None] = lambda: None
    ) -> Negative:
        """Both screens as they show now, for develop, which takes each in its turn. What then
        sends, the console gets right after it was asked for them."""
        negative = Negative(*await read_changes(connection, self._picture, then=then))
        self._picture = negative.changes.picture
        return negative

    def develop(self, negative: Negative) -> Screenshot:
        try:
            self._lay_out(negative.changes)
            self._put(_changed(negative.changes.stripes), negative.block)
        except ProtocolError:
            self._picture = _NO_PICTURE
            raise
        top, bottom = self._images
        return Screenshot(top, bottom, bool(negative.changes.between_frames))

    def _lay_out(self, changes: ScreenChangesResponse) -> None:
        layouts = (
            _Layout(changes.top_format, changes.top_width, changes.height),
            _Layout(changes.bottom_format, changes.bottom_width, changes.height),
        )
        if layouts != self._layouts:
            self._layouts = layouts
            self._pixels = tuple(bytearray(layout.size) for layout in layouts)
            self._images = [layout.image(bytes(layout.size)) for layout in layouts]

    def _put(self, stripes: list[int], block: bytes) -> None:
        """Puts the stripes that the block holds in their places, and makes the images of the
        screens that have any anew."""
        top, bottom = self._layouts
        of_top = [stripe for stripe in stripes if stripe < top.stripes]
        of_bottom = [stripe - top.stripes for stripe in stripes[len(of_top) :]]
        if of_bottom and of_bottom[-1] >= bottom.stripes:
            raise ProtocolError(f"the screens have no stripe {stripes[-1]}")
        top_size, bottom_size = _room(of_top, top), _room(of_bottom, bottom)
        differences = lz4.decompress(block, top_size + bottom_size)
        parts = (of_top, differences[:top_size]), (of_bottom, differences[top_size:])
        for index, (own, part) in enumerate(parts):
            if own:
                layout, pixels = self._layouts[index], self._pixels[index]
                _put_stripes(pixels, layout, own, part)
                self._images[index] = layout.image(bytes(pixels))


def _changed(mask: bytes) -> list[int]:
    return [index for index in range(8 * len(mask)) if mask[index // 8] >> index % 8 & 1]


def _room(stripes: list[int], layout: _Layout) -> int:
    """How many bytes these stripes take; the last of a screen may be narrower."""
    size = layout.stripe_size
    return sum(min(size, layout.size - stripe * size) for stripe in stripes)


def _put_stripes(
    pixels: bytearray, layout: _Layout, stripes: list[int], differences: bytes
) -> None:
    content = undo_difference(differences, pixel_size(layout.pixel_format))
    size = layout.stripe_size
    for index, stripe in enumerate(stripes):
        part = content[index * size : (index + 1) * size]
        pixels[stripe * size : stripe * size + len(part)] = part


async def read_changes(
    connection: Connection,
    since: int,
    *,
    at_leisure: bool = False,
    then: Callable[[], None] = lambda: None,
) -> tuple[ScreenChangesResponse, bytes]:
    """What changed on both screens since that picture, 0 for none, and the block that holds it.
    At leisure, a game makes the picture in the time that it leaves over, and a frame may be half
    drawn on it."""
    wanted = ScreenChangesRequest(since, int(at_leisure))
    async with connection.picture:
        coming = connection.post(wanted, ScreenChangesResponse)
        then()
        changes = await coming
        rest = await read_block(connection, len(changes.data), changes.size)
    return changes, changes.data + rest


async def take_whole(
    connection: Connection, encoding: ScreenshotEncoding = ScreenshotEncoding.LZ4_DELTA
) -> Screenshot:
    """Both screens as they show now, the way that every build of the agent knows."""
    async with connection.picture:
        shown = await connection.request(ScreenshotRequest(encoding), ScreenshotResponse)
        pixels = await read_block(connection, 0, shown.size)
    if shown.encoding is not encoding:
        raise ProtocolError(f"asked for {encoding.name}, received {shown.encoding.name}")
    top = _Layout(shown.top_format, shown.top_width, shown.height)
    bottom = _Layout(shown.bottom_format, shown.bottom_width, shown.height)
    if encoding is ScreenshotEncoding.LZ4_DELTA:
        differences = lz4.decompress(pixels, top.size + bottom.size)
        pixels = undo_difference(
            differences[: top.size], pixel_size(top.pixel_format)
        ) + undo_difference(differences[top.size :], pixel_size(bottom.pixel_format))
    elif len(pixels) != top.size + bottom.size:
        raise ProtocolError(f"a screenshot of {len(pixels)} bytes does not match its screens")
    return Screenshot(
        top.image(pixels[: top.size]),
        bottom.image(pixels[top.size :]),
        bool(shown.between_frames),
    )


async def read_block(connection: Connection, start: int, size: int) -> bytes:
    """The rest of the picture that the console was asked for last, from start on."""
    parts: list[bytes] = []
    await connection.pipeline(
        _reads(start, size), ScreenshotReadResponse, lambda chunk: parts.append(chunk.data)
    )
    received = b"".join(parts)
    if len(received) != size - start:
        raise ProtocolError(f"expected {size - start} bytes, received {len(received)}")
    return received


def _reads(start: int, size: int) -> Iterator[ScreenshotReadRequest]:
    for offset in range(start, size, SCREENSHOT_CHUNK_SIZE):
        yield ScreenshotReadRequest(offset, SCREENSHOT_CHUNK_SIZE)
