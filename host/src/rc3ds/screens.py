"""Turns the pixels of a screenshot into images and writes them as PNG.

The display keeps a screen as columns from left to right, each one a run of
pixels from the bottom of the screen up.
"""

from __future__ import annotations

import struct
import sys
import zlib
from array import array
from dataclasses import dataclass
from functools import cache, lru_cache

from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import PixelFormat

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_TRUECOLOR = 2
_PNG_COMPRESSION_LEVEL = 6
_RGB = 3
_PIXEL_SIZES = {
    PixelFormat.RGBA8: 4,
    PixelFormat.BGR8: 3,
    PixelFormat.RGB565: 2,
    PixelFormat.RGB5A1: 2,
    PixelFormat.RGBA4: 2,
}
_CHANNEL_OFFSETS = {
    PixelFormat.RGBA8: (3, 2, 1),
    PixelFormat.BGR8: (2, 1, 0),
}


@dataclass(frozen=True, slots=True)
class Image:
    """Rows from the top down, three bytes of red, green and blue per pixel."""

    width: int
    height: int
    rgb: bytes


def pixel_size(pixel_format: PixelFormat) -> int:
    return _PIXEL_SIZES[pixel_format]


def undo_difference(data: bytes, pixel_size: int) -> bytes:
    """Undoes the lz4_delta filter: each byte had the same byte of the pixel before taken away.

    Each pixel is the sum of all differences up to its own. Added to themselves a pixel on,
    then two, then four, all of them have their sums at once.
    """
    size, shift = len(data), 8 * pixel_size
    low, high = _byte_masks(size)
    every = low | high
    sums = int.from_bytes(data, "little")
    while shift < 8 * size:
        before = sums << shift & every
        sums = (sums & low) + (before & low) ^ (sums ^ before) & high
        shift *= 2
    return sums.to_bytes(size, "little")


@lru_cache(maxsize=4)
def _byte_masks(size: int) -> tuple[int, int]:
    """The low seven bits of so many bytes, and the highest bit of each."""
    return int.from_bytes(b"\x7f" * size, "little"), int.from_bytes(b"\x80" * size, "little")


def screen_image(data: bytes, pixel_format: PixelFormat, width: int, height: int) -> Image:
    """The image in data, laid out as the display keeps it."""
    if len(data) != width * height * pixel_size(pixel_format):
        raise ProtocolError(
            f"{len(data)} bytes cannot hold a {width}x{height} screen in {pixel_format.name}"
        )
    if pixel_format in _CHANNEL_OFFSETS:
        return Image(width, height, _rows_of_bytes(data, pixel_format, width, height))
    return Image(width, height, _rows_of_halfwords(data, pixel_format, width, height))


def _rows_of_bytes(data: bytes, pixel_format: PixelFormat, width: int, height: int) -> bytes:
    size = pixel_size(pixel_format)
    column = height * size
    row_length = width * _RGB
    rgb = bytearray(row_length * height)
    for y in range(height):
        start = (height - 1 - y) * size
        row_start = y * row_length
        for channel, offset in enumerate(_CHANNEL_OFFSETS[pixel_format]):
            first = start + offset
            rgb[row_start + channel : row_start + row_length : _RGB] = data[
                first : first + width * column : column
            ]
    return bytes(rgb)


def _rows_of_halfwords(data: bytes, pixel_format: PixelFormat, width: int, height: int) -> bytes:
    values = array("H", data)
    if sys.byteorder == "big":
        values.byteswap()
    colours = _halfword_colours(pixel_format)
    return b"".join(
        colours[value]
        for y in range(height)
        for value in values[height - 1 - y : height * width : height]
    )


@cache
def _halfword_colours(pixel_format: PixelFormat) -> tuple[bytes, ...]:
    return tuple(_halfword_colour(pixel_format, value) for value in range(1 << 16))


def _halfword_colour(pixel_format: PixelFormat, value: int) -> bytes:
    if pixel_format == PixelFormat.RGB565:
        red, green, blue = value >> 11, value >> 5 & 0x3F, value & 0x1F
        return bytes((_widen(red, 5), _widen(green, 6), _widen(blue, 5)))
    if pixel_format == PixelFormat.RGB5A1:
        red, green, blue = value >> 11, value >> 6 & 0x1F, value >> 1 & 0x1F
        return bytes((_widen(red, 5), _widen(green, 5), _widen(blue, 5)))
    red, green, blue = value >> 12, value >> 8 & 0xF, value >> 4 & 0xF
    return bytes((_widen(red, 4), _widen(green, 4), _widen(blue, 4)))


def _widen(value: int, bits: int) -> int:
    """Repeats the high bits into the low ones, so the darkest and brightest stay exact."""
    return (value << (8 - bits) | value >> (2 * bits - 8)) & 0xFF


def stack(top: Image, bottom: Image) -> Image:
    """The two screens as the console holds them: the narrower one centred below."""
    width = max(top.width, bottom.width)
    return Image(width, top.height + bottom.height, _centred(top, width) + _centred(bottom, width))


def _centred(image: Image, width: int) -> bytes:
    if image.width == width:
        return image.rgb
    left = bytes((width - image.width) // 2 * _RGB)
    right = bytes((width - image.width - len(left) // _RGB) * _RGB)
    row_length = image.width * _RGB
    return b"".join(
        left + image.rgb[start : start + row_length] + right
        for start in range(0, len(image.rgb), row_length)
    )


def png(image: Image) -> bytes:
    row_length = image.width * _RGB
    scanlines = b"".join(
        b"\x00" + image.rgb[start : start + row_length]
        for start in range(0, len(image.rgb), row_length)
    )
    header = struct.pack(">IIBBBBB", image.width, image.height, 8, _PNG_TRUECOLOR, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(scanlines, _PNG_COMPRESSION_LEVEL))
        + _chunk(b"IEND", b"")
    )


def _chunk(kind: bytes, body: bytes) -> bytes:
    checksum = zlib.crc32(kind + body)
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", checksum)
