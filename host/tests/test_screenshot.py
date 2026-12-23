from __future__ import annotations

import asyncio
import random
from typing import cast

import lz4.block
import pytest

from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.codec import Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import (
    ErrorCode,
    PixelFormat,
    ScreenChangesRequest,
    ScreenChangesResponse,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
)
from rc3ds.screens import pixel_size, screen_image
from rc3ds.screenshot import STRIPE_WIDTH, Mirror

HEIGHT = 16
FIRST_BYTES = 100
"""How much of a block comes with the reply; the rest is read."""


class Screen:
    def __init__(self, pixel_format: PixelFormat, width: int) -> None:
        self.format = pixel_format
        self.width = width
        self.pixel_size = pixel_size(pixel_format)
        self.stripe_size = STRIPE_WIDTH * HEIGHT * self.pixel_size
        self.pixels = bytearray(width * HEIGHT * self.pixel_size)

    def stripes(self) -> list[bytes]:
        size = self.stripe_size
        return [bytes(self.pixels[at : at + size]) for at in range(0, len(self.pixels), size)]

    def differences(self, pixels: bytes) -> bytes:
        size = self.pixel_size
        before = bytes(size) + pixels
        return bytes((byte - earlier) & 0xFF for byte, earlier in zip(pixels, before, strict=False))

    def rgb(self) -> bytes:
        return screen_image(bytes(self.pixels), self.format, self.width, HEIGHT).rgb


class Console:
    """Serves the changes of its screens as the device does."""

    def __init__(self, top: Screen, bottom: Screen) -> None:
        self.top = top
        self.bottom = bottom
        self.sent: list[int] = []
        self.picture = asyncio.Lock()
        self._shown: list[bytes] = []
        self._picture = 0
        self._block = b""

    def post(self, message: Message, _: type[Message]) -> asyncio.Task[Message]:
        return asyncio.create_task(self._answer(message))

    async def _answer(self, message: Message) -> Message:
        assert isinstance(message, ScreenChangesRequest)
        top, bottom = self.top.stripes(), self.bottom.stripes()
        now = top + bottom
        known = self._shown if message.since == self._picture != 0 else [b""] * len(now)
        changed = [index for index, stripe in enumerate(now) if stripe != known[index]]
        mask = bytearray(-(-len(now) // 8))
        for index in changed:
            mask[index // 8] |= 1 << index % 8
        self._block = lz4.block.compress(
            self.top.differences(b"".join(now[index] for index in changed if index < len(top)))
            + self.bottom.differences(
                b"".join(now[index] for index in changed if index >= len(top))
            ),
            store_size=False,
        )
        self.sent.append(len(changed))
        self._shown, self._picture = now, self._picture + 1
        return ScreenChangesResponse(
            picture=self._picture,
            top_format=self.top.format,
            top_width=self.top.width,
            bottom_format=self.bottom.format,
            bottom_width=self.bottom.width,
            height=HEIGHT,
            between_frames=1,
            stripes=bytes(mask),
            size=len(self._block),
            data=self._block[:FIRST_BYTES],
        )

    async def pipeline(self, requests, _, on_reply) -> None:  # type: ignore[no-untyped-def]
        for read in requests:
            assert isinstance(read, ScreenshotReadRequest)
            on_reply(ScreenshotReadResponse(self._block[read.offset :][: read.length]))


def a_console(top: PixelFormat, bottom: PixelFormat) -> Console:
    return Console(Screen(top, 40), Screen(bottom, 28))


async def assert_mirrored(mirror: Mirror, console: Console) -> None:
    shot = await mirror.look(cast(Connection, console))
    assert shot.top.rgb == console.top.rgb()
    assert shot.bottom.rgb == console.bottom.rgb()


@pytest.mark.parametrize("bottom", [PixelFormat.RGB565, PixelFormat.BGR8])
@pytest.mark.parametrize("top", [PixelFormat.BGR8, PixelFormat.RGBA8])
async def test_a_mirror_follows_the_screens(top: PixelFormat, bottom: PixelFormat) -> None:
    dice = random.Random(3)
    console, mirror = a_console(top, bottom), Mirror()
    await assert_mirrored(mirror, console)
    for _ in range(30):
        for screen in (console.top, console.bottom):
            for _ in range(dice.randrange(4)):
                at = dice.randrange(len(screen.pixels) - 60)
                screen.pixels[at : at + 60] = dice.randbytes(60)
        await assert_mirrored(mirror, console)


async def test_only_the_stripes_that_changed_are_sent() -> None:
    console, mirror = a_console(PixelFormat.BGR8, PixelFormat.RGB565), Mirror()
    await assert_mirrored(mirror, console)
    console.top.pixels[0] = console.top.pixels[-1] = console.bottom.pixels[-1] = 9
    await assert_mirrored(mirror, console)
    await assert_mirrored(mirror, console)

    assert console.sent == [9, 3, 0]


async def test_screens_of_another_kind_replace_those_it_had() -> None:
    console, mirror = a_console(PixelFormat.BGR8, PixelFormat.RGB565), Mirror()
    await assert_mirrored(mirror, console)
    another = a_console(PixelFormat.RGBA8, PixelFormat.BGR8)
    another.top.pixels[:] = random.Random(5).randbytes(len(another.top.pixels))

    await assert_mirrored(mirror, another)


async def test_a_block_that_does_not_hold_its_stripes_leaves_no_picture() -> None:
    console, mirror = a_console(PixelFormat.BGR8, PixelFormat.RGB565), Mirror()
    await assert_mirrored(mirror, console)
    differences, console.top.differences = console.top.differences, lambda pixels: pixels[1:]  # type: ignore[method-assign]
    console.top.pixels[0] = 7
    with pytest.raises(ProtocolError):
        await mirror.look(cast(Connection, console))

    console.top.differences = differences  # type: ignore[method-assign]
    await assert_mirrored(mirror, console)
    assert console.sent[-1] == 9


async def test_a_picture_may_be_taken_before_the_last_is_developed() -> None:
    console, mirror = a_console(PixelFormat.BGR8, PixelFormat.RGB565), Mirror()
    first = await mirror.take(cast(Connection, console))
    before = console.top.rgb()
    console.top.pixels[0] = 9

    second = await mirror.take(cast(Connection, console), then=lambda: console.sent.append(-1))

    assert mirror.develop(first).top.rgb == before
    assert mirror.develop(second).top.rgb == console.top.rgb()
    assert console.sent == [9, -1, 1]


async def test_a_refusal_is_told() -> None:
    class Refuses:
        picture = asyncio.Lock()

        def post(self, *_: object) -> asyncio.Future[Message]:
            refusal: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
            refusal.set_exception(
                RemoteError(ErrorCode.OPERATION_FAILED, "could not read the screens")
            )
            return refusal

    with pytest.raises(RemoteError, match="could not read"):
        await Mirror().look(cast(Connection, Refuses()))
