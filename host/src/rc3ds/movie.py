"""Writes images one after another as a film: an animated PNG by itself, and anything else, such
as MP4, WebM or GIF, with ffmpeg."""

from __future__ import annotations

import contextlib
import shutil
import struct
import subprocess
from collections.abc import Callable, Iterator
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

from rc3ds.screens import PNG_SIGNATURE, Image, png_chunk, png_header, png_rows

ANIMATED_PNG = frozenset({".png", ".apng"})
_RGB = 3
_LONGEST = 0xFFFF
_FOREVER = 0
_LEAVE_IT, _OVERWRITE = 0, 0
"""What becomes of a frame after it shows, and how the next one is drawn on it."""
_SCALE = 2
"""Most formats keep the colour of two by two pixels as one, so each pixel becomes that many."""
_GIF_FILTERS = (
    "fps=30,split[film][colours];[colours]palettegen[palette];[film][palette]paletteuse=dither=none"
)

Add = Callable[[Image], None]


class MovieError(Exception):
    """A film could not be written."""


@contextlib.contextmanager
def writer(path: Path, frames_per_second: float) -> Iterator[Add]:
    """What adds the next image, all of them of one size, to the film at path."""
    if path.suffix.lower() in ANIMATED_PNG:
        with path.open("wb") as file:
            animation = _AnimatedPng(file, frames_per_second)
            yield animation.add
            animation.finish()
        return
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise MovieError(f"{path.name} needs ffmpeg, which is not installed; a .png does not")
    encoder = _Ffmpeg(ffmpeg, path, frames_per_second)
    try:
        yield encoder.add
    except BaseException:
        encoder.give_up()
        raise
    encoder.finish()


class _AnimatedPng:
    """Each frame holds the rows that changed since the one before it."""

    def __init__(self, file: BinaryIO, frames_per_second: float) -> None:
        self._file = file
        self._delay = Fraction(1 / frames_per_second).limit_denominator(1000)
        self._last: Image | None = None
        self._rows = (0, 0)
        self._shown = 0
        self._frames = 0
        self._sequence = 0

    def add(self, image: Image) -> None:
        if self._last is None:
            self._file.write(PNG_SIGNATURE + png_header(image.width, image.height))
            self._counted_at = self._file.tell()
            self._write_count()
            self._rows = (0, image.height)
        elif image.rgb == self._last.rgb:
            self._shown += 1
            return
        else:
            self._write_frame()
            self._rows = _changed_rows(self._last, image)
        self._last, self._shown = image, 1

    def finish(self) -> None:
        if self._last is None:
            raise MovieError("a film needs at least one image")
        self._write_frame()
        self._file.write(png_chunk(b"IEND", b""))
        self._file.seek(self._counted_at)
        self._write_count()

    def _write_count(self) -> None:
        self._file.write(png_chunk(b"acTL", struct.pack(">II", self._frames, _FOREVER)))

    def _write_frame(self) -> None:
        """The last image, now that it is known for how long it shows."""
        image = self._last
        assert image is not None
        top, bottom = self._rows
        delay = _delay(self._delay * self._shown)
        place = struct.pack(">IIII", image.width, bottom - top, 0, top)
        shown = struct.pack(">HHBB", delay.numerator, delay.denominator, _LEAVE_IT, _OVERWRITE)
        self._file.write(png_chunk(b"fcTL", self._next() + place + shown))
        row_length = image.width * _RGB
        rows = png_rows(image.rgb[top * row_length : bottom * row_length], image.width)
        if self._frames == 0:
            self._file.write(png_chunk(b"IDAT", rows))
        else:
            self._file.write(png_chunk(b"fdAT", self._next() + rows))
        self._frames += 1

    def _next(self) -> bytes:
        self._sequence += 1
        return struct.pack(">I", self._sequence - 1)


def _delay(seconds: Fraction) -> Fraction:
    """As a frame can tell it, in two numbers of 16 bits."""
    if seconds.numerator <= _LONGEST:
        return seconds
    return Fraction(min(round(100 * seconds), _LONGEST), 100)


def _changed_rows(before: Image, after: Image) -> tuple[int, int]:
    """The first row that differs and the one after the last, of two images that do."""
    row_length = after.width * _RGB
    changed = [
        y
        for y in range(after.height)
        if before.rgb[y * row_length : (y + 1) * row_length]
        != after.rgb[y * row_length : (y + 1) * row_length]
    ]
    return changed[0], changed[-1] + 1


class _Ffmpeg:
    def __init__(self, ffmpeg: str, path: Path, frames_per_second: float) -> None:
        self._command = [ffmpeg, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24"]
        self._rate = f"{frames_per_second:.4f}"
        self._path = path
        self._process: subprocess.Popen[bytes] | None = None

    def add(self, image: Image) -> None:
        process = self._process or self._start(image)
        assert process.stdin is not None
        try:
            process.stdin.write(image.rgb)
        except BrokenPipeError:
            self.finish()

    def _start(self, image: Image) -> subprocess.Popen[bytes]:
        size = f"{image.width}x{image.height}"
        self._process = subprocess.Popen(
            [
                *self._command,
                *("-s", size, "-r", self._rate, "-i", "-"),
                *_encoding(self._path.suffix.lower()),
                str(self._path),
            ],
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return self._process

    def finish(self) -> None:
        if self._process is None:
            raise MovieError("a film needs at least one image")
        _, errors = self._process.communicate()
        if self._process.returncode != 0:
            told = errors.decode(errors="replace").strip()
            raise MovieError(f"ffmpeg could not write {self._path}: {told}")

    def give_up(self) -> None:
        if self._process is not None:
            self._process.kill()
            self._process.communicate()


def _encoding(suffix: str) -> list[str]:
    if suffix == ".gif":
        return ["-filter_complex", _GIF_FILTERS]
    return ["-vf", f"scale=iw*{_SCALE}:-1:flags=neighbor", "-pix_fmt", "yuv420p", "-crf", "16"]
