"""Compares a screenshot with a golden image, a PNG that holds what the screen should show.

The 3DS shows the same pixels for the same frame, so by default every pixel
must match. A tolerance allows small differences per channel, a count or a
share of pixels may differ, and regions can be left out, for a clock or an
animation.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from rc3ds.screens import Image, png

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_RGB = 3
_CHANNELS = {2: 3, 6: 4}
"""Bytes per pixel of the PNG colour types read: truecolour, and truecolour with alpha."""
_REGION = re.compile(r"(\d+),(\d+),(\d+),(\d+)")
_SHARE = re.compile(r"(\d+(?:\.\d+)?)%")
_DIFFERENT = (255, 0, 0)
_DIM = 3
MOST_CHANNEL_DIFFERENCE = 255


class GoldenError(Exception):
    """A golden image that cannot be read or compared."""


@dataclass(frozen=True, slots=True)
class Region:
    x: int
    y: int
    width: int
    height: int

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height

    def __str__(self) -> str:
        return f"{self.x},{self.y},{self.width},{self.height}"


def parse_region(text: str) -> Region:
    """X,Y,WIDTH,HEIGHT in pixels from the top left corner."""
    match = _REGION.fullmatch(text.strip())
    if match is None:
        raise GoldenError(f"{text!r} is not X,Y,WIDTH,HEIGHT")
    return Region(*(int(group) for group in match.groups()))


@dataclass(frozen=True, slots=True)
class Allowance:
    """How many pixels may differ: a count, or a share of those compared."""

    count: int | None = None
    percent: float | None = None

    def of(self, compared: int) -> int:
        if self.percent is not None:
            return int(compared * self.percent / 100)
        return self.count or 0

    def __str__(self) -> str:
        return f"{self.percent:g}%" if self.percent is not None else str(self.count or 0)


def parse_allowance(text: str) -> Allowance:
    """A count of pixels such as 25, or a share such as 0.5%."""
    share = _SHARE.fullmatch(text.strip())
    if share is not None:
        percent = float(share.group(1))
        if percent > 100:
            raise GoldenError(f"{text!r} is more than every pixel")
        return Allowance(percent=percent)
    if not text.strip().isdecimal():
        raise GoldenError(f"{text!r} is not a number of pixels or a share such as 0.5%")
    return Allowance(count=int(text))


@dataclass(frozen=True, slots=True)
class Comparison:
    compared: int
    """Pixels outside the regions left out."""
    different: int
    """Pixels with a channel that differs by more than the tolerance."""
    largest: int
    """The largest difference of any channel, 0 to 255."""
    allowed: int
    tolerance: int = 0

    @property
    def matches(self) -> bool:
        return self.different <= self.allowed

    def __str__(self) -> str:
        beyond = f" by more than {self.tolerance}" if self.tolerance else ""
        return (
            f"{self.different} of {self.compared} pixels differ{beyond}, {self.allowed} allowed; "
            f"the largest channel difference is {self.largest}"
        )


@dataclass(frozen=True, slots=True)
class Expectation:
    """A golden image and how closely a screenshot must match it."""

    golden: Path
    tolerance: int = 0
    allowance: Allowance | None = None
    ignore: tuple[Region, ...] = ()


class GoldenMismatchError(GoldenError):
    """A screenshot that does not match its golden image."""


def read_png(data: bytes, source: str = "the image") -> Image:
    """An 8-bit truecolour PNG, with or without alpha and not interlaced; alpha is dropped."""
    if not data.startswith(_SIGNATURE):
        raise GoldenError(f"{source} is not a PNG file")
    header, compressed = _chunks(data, source)
    width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", header)
    channels = _CHANNELS.get(colour)
    if depth != 8 or channels is None or interlace != 0:
        raise GoldenError(
            f"{source} is not an 8-bit RGB or RGBA PNG without interlacing, "
            "as rc3ds writes and image editors keep"
        )
    try:
        raw = zlib.decompress(compressed)
    except zlib.error as error:
        raise GoldenError(f"{source} has damaged image data: {error}") from None
    stride = width * channels
    if len(raw) != (stride + 1) * height:
        raise GoldenError(f"{source} holds {len(raw)} bytes of rows, not {(stride + 1) * height}")
    pixels = _unfilter(raw, stride, height, channels, source)
    if channels == _RGB:
        return Image(width, height, pixels)
    rgb = bytearray(width * height * _RGB)
    for channel in range(_RGB):
        rgb[channel::_RGB] = pixels[channel::channels]
    return Image(width, height, bytes(rgb))


def _chunks(data: bytes, source: str) -> tuple[bytes, bytes]:
    """The IHDR body and the IDAT bodies joined."""
    offset = len(_SIGNATURE)
    header = b""
    compressed = bytearray()
    while offset + 8 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        body = data[offset + 8 : offset + 8 + length]
        if len(body) != length:
            break
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            compressed += body
        elif kind == b"IEND":
            if len(header) != 13 or not compressed:
                break
            return header, bytes(compressed)
        offset += 12 + length
    raise GoldenError(f"{source} is a damaged or incomplete PNG")


def _unfilter(raw: bytes, stride: int, height: int, size: int, source: str) -> bytes:
    """Undoes PNG's per-row filters: none, sub, up, average and Paeth."""
    out = bytearray(stride * height)
    previous = bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        kind = raw[start]
        line = bytearray(raw[start + 1 : start + 1 + stride])
        if kind == 1:
            for index in range(size, stride):
                line[index] = (line[index] + line[index - size]) & 0xFF
        elif kind == 2:
            line = bytearray((a + b) & 0xFF for a, b in zip(line, previous, strict=True))
        elif kind == 3:
            for index in range(stride):
                left = line[index - size] if index >= size else 0
                line[index] = (line[index] + (left + previous[index]) // 2) & 0xFF
        elif kind == 4:
            for index in range(stride):
                left = line[index - size] if index >= size else 0
                corner = previous[index - size] if index >= size else 0
                line[index] = (line[index] + _paeth(left, previous[index], corner)) & 0xFF
        elif kind != 0:
            raise GoldenError(f"{source} uses filter {kind} on row {row}, which PNG does not have")
        out[row * stride : (row + 1) * stride] = line
        previous = line
    return bytes(out)


def _paeth(left: int, above: int, corner: int) -> int:
    estimate = left + above - corner
    to_left, to_above, to_corner = (
        abs(estimate - left),
        abs(estimate - above),
        abs(estimate - corner),
    )
    if to_left <= to_above and to_left <= to_corner:
        return left
    return above if to_above <= to_corner else corner


def compare(
    actual: Image,
    golden: Image,
    *,
    tolerance: int = 0,
    allowance: Allowance | None = None,
    ignore: Sequence[Region] = (),
) -> Comparison:
    _same_size(actual, golden)
    allowed = allowance or Allowance()
    compared = actual.width * actual.height - _ignored(actual, ignore)
    different, largest = 0, 0
    for _, _, difference in _differences(actual, golden, ignore):
        largest = max(largest, difference)
        different += difference > tolerance
    return Comparison(compared, different, largest, allowed.of(compared), tolerance)


def difference_image(
    actual: Image, golden: Image, *, tolerance: int = 0, ignore: Sequence[Region] = ()
) -> Image:
    """The screenshot dimmed, with each pixel past the tolerance in red."""
    _same_size(actual, golden)
    shown = bytearray(value // _DIM for value in actual.rgb)
    for x, y, difference in _differences(actual, golden, ignore):
        if difference > tolerance:
            start = (y * actual.width + x) * _RGB
            shown[start : start + _RGB] = bytes(_DIFFERENT)
    return Image(actual.width, actual.height, bytes(shown))


def _same_size(actual: Image, golden: Image) -> None:
    if (actual.width, actual.height) != (golden.width, golden.height):
        raise GoldenError(
            f"the golden image is {golden.width}x{golden.height}, "
            f"the screenshot {actual.width}x{actual.height}"
        )


def _ignored(image: Image, ignore: Sequence[Region]) -> int:
    if not ignore:
        return 0
    return sum(
        any(region.contains(x, y) for region in ignore)
        for y in range(image.height)
        for x in range(image.width)
    )


def _differences(
    actual: Image, golden: Image, ignore: Sequence[Region]
) -> Iterator[tuple[int, int, int]]:
    """Each pixel that is not the same, outside the regions, with its largest channel difference."""
    row_length = actual.width * _RGB
    for y in range(actual.height):
        start = y * row_length
        mine = actual.rgb[start : start + row_length]
        theirs = golden.rgb[start : start + row_length]
        if mine == theirs:
            continue
        for x in range(actual.width):
            pixel = x * _RGB
            if mine[pixel : pixel + _RGB] == theirs[pixel : pixel + _RGB]:
                continue
            if any(region.contains(x, y) for region in ignore):
                continue
            yield x, y, max(abs(mine[pixel + c] - theirs[pixel + c]) for c in range(_RGB))


def check(actual: Image, expectation: Expectation, *, update: bool = False) -> str:
    """Compares a screenshot with its golden image and says how it went.

    A mismatch leaves the screenshot and a picture of its differences beside the
    golden image and raises GoldenMismatchError; update records the screenshot as
    the golden image instead.
    """
    golden = expectation.golden
    if not golden.exists():
        if not update:
            raise GoldenError(f"{golden} does not exist; --update records the screenshot as it")
        return _record(actual, golden, "recorded")
    expected = read_png(golden.read_bytes(), str(golden))
    if update and (expected.width, expected.height) != (actual.width, actual.height):
        return _record(actual, golden, "updated")
    result = compare(
        actual,
        expected,
        tolerance=expectation.tolerance,
        allowance=expectation.allowance,
        ignore=expectation.ignore,
    )
    if result.matches:
        _forget_failure(golden)
        return f"matches {golden}: {result}"
    if update:
        return f"{_record(actual, golden, 'updated')}, where {result}"
    actual_file, diff_file = side_files(golden)
    write(actual_file, actual)
    shown = difference_image(
        actual, expected, tolerance=expectation.tolerance, ignore=expectation.ignore
    )
    write(diff_file, shown)
    raise GoldenMismatchError(
        f"the screenshot does not match {golden}: {result}; see {actual_file} and {diff_file}"
    )


def _record(actual: Image, golden: Path, how: str) -> str:
    write(golden, actual)
    _forget_failure(golden)
    return f"{how} {golden} ({actual.width}x{actual.height})"


def _forget_failure(golden: Path) -> None:
    for left in side_files(golden):
        left.unlink(missing_ok=True)


def side_files(golden: Path) -> tuple[Path, Path]:
    """Where a failed comparison leaves the screenshot and the picture of its differences."""
    return golden.with_suffix(".actual.png"), golden.with_suffix(".diff.png")


def write(path: Path, image: Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png(image))
