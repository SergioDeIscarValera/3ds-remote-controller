"""Films a recorded game: goes back and takes every frame of it as the console showed it.

A replay shows the same frames again whatever time it is given, so none is lost, however long
the network takes to bring one.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from pathlib import Path

from rc3ds import metrics, movie, recording
from rc3ds.probe import REFRESH_SECONDS, Probe
from rc3ds.recording import RecordingError
from rc3ds.screens import Image, below, beside
from rc3ds.screenshot import Mirror, Negative, Screen, Screenshot
from rc3ds.turns import in_turn

DEFAULT_FRAMES = 300
MOST_IN_A_STRIP = 24
_STRIP_COLUMNS = 4

Progress = Callable[[int, int], None]


@dataclass(frozen=True, slots=True)
class Stretch:
    """The recorded frames from first to last."""

    first: int
    last: int

    def __len__(self) -> int:
        return self.last - self.first + 1


@dataclass(frozen=True, slots=True)
class Filmed:
    stretch: Stretch
    path: Path
    frames_per_second: float
    seconds: float


@dataclass(frozen=True, slots=True)
class Strip:
    """Some frames side by side, from left to right and from the top down."""

    image: Image
    frames: tuple[int, ...]


@in_turn
async def film(
    probe: Probe,
    path: Path,
    *,
    screen: Screen = "both",
    frames: int = DEFAULT_FRAMES,
    first: int | None = None,
    on_frame: Progress = lambda done, total: None,
) -> Filmed:
    """Writes so many recorded frames to a file that plays as fast as the game ran: those from
    first on, or the last ones."""
    began = time.perf_counter()
    stretch = await _stretch(probe, frames, first)
    pace = await _refreshes_a_frame(probe)
    rate = 1 / (REFRESH_SECONDS * pace)
    with movie.writer(path, rate) as add:

        def on_shown(frame: int, shot: Screenshot) -> None:
            add(shot.image(screen))
            on_frame(frame - stretch.first + 1, len(stretch))

        await _show(probe, stretch, on_shown)
    return Filmed(stretch, path, rate, time.perf_counter() - began)


@in_turn
async def strip(
    probe: Probe, *, screen: Screen, count: int, every: int, first: int | None = None
) -> Strip:
    """So many frames, each some after the one before, in one image."""
    stretch = await _stretch(probe, (count - 1) * every + 1, first)
    taken: dict[int, Image] = {}
    await _show(
        probe, stretch, lambda frame, shot: taken.update({frame: shot.image(screen)}), every
    )
    images = list(taken.values())
    rows = [
        beside(images[at : at + _STRIP_COLUMNS]) for at in range(0, len(images), _STRIP_COLUMNS)
    ]
    return Strip(below(rows), tuple(taken))


async def _stretch(probe: Probe, frames: int, first: int | None) -> Stretch:
    status = await recording.recorded(probe)
    if first is None:
        return Stretch(max(status.first, status.last - frames + 1), status.last)
    if not status.first <= first <= status.last:
        raise RecordingError(f"frame {first} is not recorded, only {status.first} to {status.last}")
    return Stretch(first, min(first + frames - 1, status.last))


async def _show(
    probe: Probe,
    stretch: Stretch,
    on_shown: Callable[[int, Screenshot], None],
    every: int = 1,
) -> None:
    """Gives what the screens show at the start of each frame. The game is where it was
    afterwards."""
    async with recording.excursion(probe):
        await probe.go_to_frame(stretch.first)
        frames = range(stretch.first, stretch.last + 1, every)
        async with contextlib.aclosing(_shots(probe, frames)) as shots:
            async for frame, shot in shots:
                on_shown(frame, shot)


async def _shots(probe: Probe, frames: range) -> AsyncGenerator[tuple[int, Screenshot], None]:
    """The pictures of these frames, from the first, which the game holds at. The next is on
    its way while the caller has one."""
    mirror = Mirror()

    def ask(frame: int) -> asyncio.Task[Negative]:
        further = frames.step if frame != frames[-1] else 0
        return asyncio.create_task(probe.look_and_step(further, mirror))

    coming = ask(frames[0])
    try:
        for frame in frames:
            negative = await coming
            if frame != frames[-1]:
                coming = ask(frame + frames.step)
                await asyncio.sleep(0)
            yield frame, mirror.develop(negative)
    finally:
        coming.cancel()
        await asyncio.gather(coming, return_exceptions=True)


async def _refreshes_a_frame(probe: Probe) -> int:
    """How many refreshes of the display a frame of the game took for the most part."""
    timed = await probe.read_metrics()
    summary = metrics.summarize(timed.start, timed.frames)
    if summary is None:
        return 1
    return max(1, round(summary.frame.p50 / 1e6 / REFRESH_SECONDS))


def describe_strip(shown: Strip) -> str:
    return (
        "from left to right and from the top down, what frames "
        f"{', '.join(map(str, shown.frames))} start with"
    )


def describe(done: Filmed) -> str:
    stretch = done.stretch
    return (
        f"filmed frames {stretch.first} to {stretch.last}, "
        f"{len(stretch) / done.frames_per_second:.1f} s at {done.frames_per_second:.0f} fps, "
        f"into {done.path} (in {done.seconds:.1f} s)"
    )
