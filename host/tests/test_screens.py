import struct
import zlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import PixelFormat
from rc3ds.screens import Image, png, screen_image, stack, undo_difference

RED, GREEN, BLUE, WHITE = b"\xff\x00\x00", b"\x00\xff\x00", b"\x00\x00\xff", b"\xff\xff\xff"


def as_display_keeps_it(rows: list[list[bytes]]) -> bytes:
    """Pixels given as rows from the top, laid out as columns from the bottom up."""
    height, width = len(rows), len(rows[0])
    return b"".join(rows[height - 1 - y][x] for x in range(width) for y in range(height))


def halfword(value: int) -> bytes:
    return struct.pack("<H", value)


def test_bgr8_comes_out_upright_as_rgb() -> None:
    data = as_display_keeps_it(
        [[b"\x00\x00\xff", b"\x00\xff\x00"], [b"\xff\x00\x00", b"\xff\xff\xff"]]
    )

    image = screen_image(data, PixelFormat.BGR8, 2, 2)

    assert image == Image(2, 2, RED + GREEN + BLUE + WHITE)


def test_rgba8_drops_the_alpha() -> None:
    data = as_display_keeps_it([[b"\x80\x30\x20\x10", b"\x00\x00\x00\xff"]])

    assert screen_image(data, PixelFormat.RGBA8, 2, 1).rgb == b"\x10\x20\x30" + RED


@pytest.mark.parametrize(
    ("pixel_format", "red", "green", "blue", "white"),
    [
        (PixelFormat.RGB565, 0xF800, 0x07E0, 0x001F, 0xFFFF),
        (PixelFormat.RGB5A1, 0xF801, 0x07C1, 0x003F, 0xFFFE),
        (PixelFormat.RGBA4, 0xF00F, 0x0F00, 0x00F0, 0xFFF0),
    ],
)
def test_sixteen_bit_colours_reach_full_brightness(
    pixel_format: PixelFormat, red: int, green: int, blue: int, white: int
) -> None:
    data = as_display_keeps_it(
        [[halfword(red), halfword(green)], [halfword(blue), halfword(white)]]
    )

    image = screen_image(data, pixel_format, 2, 2)

    assert image.rgb == RED + GREEN + BLUE + WHITE


def test_sixteen_bit_colours_spread_evenly() -> None:
    data = as_display_keeps_it([[halfword(0x0000), halfword(0x8410)]])

    assert screen_image(data, PixelFormat.RGB565, 2, 1).rgb == b"\x00\x00\x00\x84\x82\x84"


def test_pixels_that_do_not_fill_the_screen_are_refused() -> None:
    with pytest.raises(ProtocolError, match="cannot hold a 2x2 screen in BGR8"):
        screen_image(bytes(11), PixelFormat.BGR8, 2, 2)


def test_stacking_centres_the_narrower_screen_below() -> None:
    top = Image(4, 1, RED * 4)
    bottom = Image(2, 1, BLUE * 2)

    assert stack(top, bottom) == Image(4, 2, RED * 4 + bytes(3) + BLUE * 2 + bytes(3))


def test_the_png_holds_the_image_row_by_row() -> None:
    image = Image(2, 2, RED + GREEN + BLUE + WHITE)

    data = png(image)

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    chunks = []
    position = 8
    while position < len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        body = data[position + 8 : position + 8 + length]
        (checksum,) = struct.unpack(">I", data[position + 8 + length : position + 12 + length])
        assert checksum == zlib.crc32(kind + body)
        chunks.append((kind, body))
        position += 12 + length
    assert [kind for kind, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    assert struct.unpack(">IIBBBBB", chunks[0][1]) == (2, 2, 8, 2, 0, 0, 0)
    assert zlib.decompress(chunks[1][1]) == b"\x00" + RED + GREEN + b"\x00" + BLUE + WHITE


def difference(data: bytes, size: int) -> bytes:
    return data[:size] + bytes((data[i] - data[i - size]) & 0xFF for i in range(size, len(data)))


@given(st.binary(max_size=300), st.sampled_from([2, 3, 4]))
def test_undoing_the_difference_restores_the_pixels(data: bytes, size: int) -> None:
    assert undo_difference(difference(data, size), size) == data


def test_the_difference_wraps_around() -> None:
    assert undo_difference(b"\x0a\xfb\x07", 1) == b"\x0a\x05\x0c"
