from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

import pytest

from rc3ds import movie
from rc3ds.movie import MovieError
from rc3ds.screens import PNG_SIGNATURE, Image

WIDTH, HEIGHT = 5, 4
BLACK = Image(WIDTH, HEIGHT, bytes(WIDTH * HEIGHT * 3))


def with_row(image: Image, y: int, value: int) -> Image:
    row = image.width * 3
    rgb = image.rgb[: y * row] + bytes([value]) * row + image.rgb[(y + 1) * row :]
    return Image(image.width, image.height, rgb)


def chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    assert data.startswith(PNG_SIGNATURE)
    found, at = [], len(PNG_SIGNATURE)
    while at < len(data):
        (size,) = struct.unpack_from(">I", data, at)
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + size]
        assert struct.unpack_from(">I", data, at + 8 + size) == (zlib.crc32(kind + body),)
        found.append((kind, body))
        at += 12 + size
    return found


def played(path: Path) -> list[tuple[bytes, float]]:
    """What an animated PNG shows, and for how long each."""
    screen = bytearray(BLACK.rgb)
    shown: list[tuple[bytes, float]] = []
    numbers = []
    width, height, left, top, delay = 0, 0, 0, 0, 0.0
    for kind, body in chunks(path.read_bytes()):
        if kind == b"fcTL":
            number, *shape = struct.unpack(">IIIIIHHBB", body)
            numbers.append(number)
            width, height, left, top, seconds, divided_by, _, _ = shape
            delay = seconds / divided_by
        elif kind in (b"IDAT", b"fdAT"):
            if kind == b"fdAT":
                numbers.append(struct.unpack(">I", body[:4])[0])
                body = body[4:]
            assert (width, left) == (WIDTH, 0)
            rows = zlib.decompress(body)
            for y in range(height):
                row = rows[y * (width * 3 + 1) :][: width * 3 + 1]
                assert row[0] == 0
                screen[(top + y) * width * 3 : (top + y + 1) * width * 3] = row[1:]
            shown.append((bytes(screen), delay))
    assert numbers == list(range(len(numbers)))
    return shown


def test_an_animated_png_shows_every_image_for_its_time(tmp_path: Path) -> None:
    second = with_row(BLACK, 1, 7)
    third = with_row(with_row(second, 1, 0), 3, 9)
    with movie.writer(tmp_path / "film.png", 50) as add:
        for image in (BLACK, second, second, second, third):
            add(image)

    assert played(tmp_path / "film.png") == [
        (BLACK.rgb, 0.02),
        (second.rgb, 0.06),
        (third.rgb, 0.02),
    ]
    kinds = dict(chunks((tmp_path / "film.png").read_bytes()))
    assert struct.unpack(">II", kinds[b"acTL"]) == (3, 0)


def test_a_picture_may_show_for_minutes(tmp_path: Path) -> None:
    with movie.writer(tmp_path / "film.apng", 59.83) as add:
        for _ in range(9000):
            add(BLACK)

    ((_, delay),) = played(tmp_path / "film.apng")
    assert delay == pytest.approx(9000 / 59.83, abs=0.5)


@pytest.mark.parametrize("name", ["film.png", "film.mp4"])
def test_a_film_has_an_image(tmp_path: Path, name: str) -> None:
    if name.endswith(".mp4") and shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    with pytest.raises(MovieError, match="at least one"), movie.writer(tmp_path / name, 60):
        pass


def test_other_formats_say_that_they_need_ffmpeg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with (
        pytest.raises(MovieError, match=r"film\.mp4 needs ffmpeg.*a \.png does not"),
        movie.writer(tmp_path / "film.mp4", 60),
    ):
        pass


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
class TestWithFfmpeg:
    IMAGE = Image(64, 48, bytes(range(256)) * 36)

    def film(self, path: Path, images: int) -> None:
        with movie.writer(path, 60) as add:
            for _ in range(images):
                add(self.IMAGE)

    @pytest.mark.parametrize("suffix", ["mp4", "gif", "webm"])
    def test_it_writes_by_the_suffix(self, tmp_path: Path, suffix: str) -> None:
        path = tmp_path / f"film.{suffix}"
        self.film(path, 10)

        done = subprocess.run(["ffmpeg", "-i", path, "-f", "null", "-"], capture_output=True)
        assert done.returncode == 0
        assert b"Video:" in done.stderr

    def test_it_tells_why_it_could_not(self, tmp_path: Path) -> None:
        with pytest.raises(MovieError, match=r"could not write .*film\.nothing"):
            self.film(tmp_path / "film.nothing", 500)

    def test_a_film_that_is_given_up_leaves_no_process(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        encoders: list[subprocess.Popen[bytes]] = []
        start = subprocess.Popen

        def keep(*arguments: Any, **options: Any) -> subprocess.Popen[bytes]:
            encoders.append(start(*arguments, **options))
            return encoders[-1]

        monkeypatch.setattr(subprocess, "Popen", keep)

        def give_up() -> None:
            with movie.writer(tmp_path / "film.mp4", 60) as add:
                add(self.IMAGE)
                raise KeyError

        with pytest.raises(KeyError):
            give_up()
        assert [encoder.returncode is not None for encoder in encoders] == [True]
