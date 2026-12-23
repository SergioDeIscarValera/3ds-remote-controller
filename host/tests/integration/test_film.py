"""Filming the simulated game, whose first pixel counts its frames while it is recorded."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import cli, film, movie, recording, session
from rc3ds.probe import MOST_FRAMES_A_STEP, Probe
from rc3ds.protocol.messages import FrameAction
from rc3ds.recording import RecordingError
from rc3ds.screens import Image
from rc3ds.screenshot import Mirror
from tests.integration.test_mcp_server import call, text

GAME = 0x000400000F3D5B00
ELF = Path(__file__).parents[1] / "data" / "variables" / "game.elf"
TOP_ROW = 239 * 400 * 3


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    files = tmp_path_factory.mktemp("simulator")
    shutil.copy(ELF, files / "game.elf")
    return files


@pytest.fixture
async def probe(probe_port: int) -> AsyncIterator[Probe]:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        yield Probe(connection)


def count_on(image: Image) -> int:
    """The game's frames, which its lowest pixel on the left tells as blue, green and red."""
    red, green, blue = image.rgb[TOP_ROW : TOP_ROW + 3]
    return int(blue | green << 8 | red << 16)


async def record(probe: Probe, frames: int) -> int:
    """Records so many frames and gives the first."""
    await probe.pause()
    started = await recording.start(probe, GAME, known=ELF, interval=10, room=1 << 20)
    await probe.step(frames)
    return started.frame


@pytest.fixture
def filmed(monkeypatch: pytest.MonkeyPatch) -> list[Image]:
    """The images that go into a video."""
    images: list[Image] = []
    add = movie._AnimatedPng.add

    def keep(self: movie._AnimatedPng, image: Image) -> None:
        images.append(image)
        add(self, image)

    monkeypatch.setattr(movie._AnimatedPng, "add", keep)
    return images


async def test_a_film_has_every_frame(probe: Probe, filmed: list[Image], tmp_path: Path) -> None:
    first = await record(probe, 40)
    start = count_on((await probe.screenshot()).top) - 40
    progress: list[tuple[int, int]] = []

    done = await film.film(
        probe,
        tmp_path / "film.png",
        frames=25,
        first=first + 5,
        on_frame=lambda each, total: progress.append((each, total)),
    )

    assert [count_on(image) for image in filmed] == list(range(start + 5, start + 30))
    assert (filmed[0].width, filmed[0].height) == (400, 480)
    assert (done.stretch.first, done.stretch.last) == (first + 5, first + 29)
    assert progress == [(each, 25) for each in range(1, 26)]
    status = await probe.frame_control()
    assert (status.held, status.frame) == (True, first + 40)


@pytest.mark.parametrize("frames", [1, 60, 61, 200])
async def test_a_picture_shows_the_last_frame_of_the_step_before(probe: Probe, frames: int) -> None:
    await record(probe, 1)
    mirror = Mirror()
    before = count_on((await probe.screenshot(mirror)).top)

    first = mirror.develop(await probe.look_and_step(frames, mirror))
    then = mirror.develop(await probe.look_and_step(0, mirror))

    assert (count_on(first.top), count_on(then.top)) == (before, before + frames)


async def test_a_picture_does_not_wait_for_a_step_without_an_end(probe: Probe) -> None:
    await probe.pause()
    await probe.frame_control(FrameAction.STEP, MOST_FRAMES_A_STEP)

    await probe.screenshot()

    status = await probe.frame_control()
    assert status.to_run > 1_000_000


async def test_the_last_frames_are_filmed_when_none_is_named(
    probe: Probe, filmed: list[Image], tmp_path: Path
) -> None:
    first = await record(probe, 20)

    done = await film.film(probe, tmp_path / "film.png", frames=8, screen="top")
    assert (done.stretch.first, done.stretch.last) == (first + 13, first + 20)
    whole = await film.film(probe, tmp_path / "film.png", frames=500, screen="top")
    assert (whole.stretch.first, whole.stretch.last) == (first, first + 20)

    counts = [count_on(image) for image in filmed]
    assert counts[:8] == counts[-8:]


async def test_a_running_game_runs_on(probe: Probe, tmp_path: Path) -> None:
    await record(probe, 20)
    await probe.resume()

    await film.film(probe, tmp_path / "film.png", frames=5)

    assert await probe.runs_freely()


async def test_a_film_that_cannot_be_written_leaves_the_game_where_it_was(
    probe: Probe, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first = await record(probe, 20)

    def refuse(self: movie._AnimatedPng, image: Image) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(movie._AnimatedPng, "add", refuse)
    with pytest.raises(OSError, match="no space"):
        await film.film(probe, tmp_path / "film.png", frames=5)

    assert (await probe.frame_control()).frame == first + 20


async def test_frames_that_are_not_recorded_are_refused(probe: Probe, tmp_path: Path) -> None:
    with pytest.raises(RecordingError, match="not being recorded"):
        await film.film(probe, tmp_path / "film.png")
    first = await record(probe, 5)
    with pytest.raises(RecordingError, match=f"only {first} to {first + 5}"):
        await film.film(probe, tmp_path / "film.png", first=first + 6)


async def test_a_strip_shows_frames_side_by_side(probe: Probe) -> None:
    first = await record(probe, 30)
    start = count_on((await probe.screenshot()).top) - 30

    shown = await film.strip(probe, screen="top", count=6, every=3, first=first + 4)

    assert shown.frames == tuple(first + 4 + 3 * each for each in range(6))
    assert (shown.image.width, shown.image.height) == (1600, 480)
    row = 1600 * 3
    counts = []
    for each in range(6):
        at = (239 + 240 * (each // 4)) * row + each % 4 * 400 * 3
        red, green, blue = shown.image.rgb[at : at + 3]
        counts.append(blue | green << 8 | red << 16)
    assert counts == [start + 4 + 3 * each for each in range(6)]


def test_the_command_tells_what_it_filmed(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async def start() -> None:
        async with await session.connect("127.0.0.1", probe_port, "tests") as connection:
            await record(Probe(connection), 12)

    asyncio.run(start())
    saved = tmp_path / "film.png"

    code = cli.main(["--host", f"127.0.0.1:{probe_port}", "film", str(saved), "--frames", "10"])

    assert code == 0
    assert "filmed frames " in capsys.readouterr().out
    assert saved.stat().st_size > 1000


async def test_agents_see_and_film_the_game(probe_port: int, tmp_path: Path) -> None:
    host = {"host": f"127.0.0.1:{probe_port}"}
    await call("reload_game", {"elf": str(ELF), **host})
    refused = await call("show_frames", dict(host))
    await call("record_game", {"every": 5, "room_mib": 1, **host})
    await call("step_frames", {"frames": 20, **host})

    strip = await call("show_frames", {"count": 3, "every": 2, **host})
    saved = tmp_path / "film.png"
    done = await call("film_game", {"save_to": str(saved), "frames": 6, **host})

    assert refused.is_error
    assert "not being recorded" in text(refused)
    assert text(strip).startswith("from left to right")
    assert strip.content[1].type == "image"
    assert text(done).startswith("filmed frames ")
    assert saved.exists()
