"""Records a running game, so that it can go back to any frame of the recording and run
again from there with the time and the input it had.
"""

from __future__ import annotations

import asyncio
import contextlib
import struct
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rc3ds import ownership
from rc3ds.connection import RemoteError
from rc3ds.dwarf import Dwarf
from rc3ds.probe import FRAME_POLL_SECONDS, REFRESH_SECONDS, Probe
from rc3ds.protocol.messages import (
    FrameAction,
    FrameControlResponse,
    RecorderMode,
    RecordingStartRequest,
    RecordingStatusResponse,
)
from rc3ds.reload import Reloader
from rc3ds.turns import in_turn, turn

DEFAULT_INTERVAL = 30
"""How many frames lie between two of the moments kept, and so at most to replay."""
MEBIBYTE = 1 << 20
DEFAULT_ROOM = 16 * MEBIBYTE
NOWHERE = 0xFFFFFFFF
"""What the console tells for a frame that there is not."""


class RecordingError(Exception):
    """What was asked is not in the recording."""


@dataclass(frozen=True, slots=True)
class Started:
    """What starting to record did."""

    frame: int
    room: int
    seconds: float


@dataclass(frozen=True, slots=True)
class Held:
    """Where the game is after it went back: at the start of a frame, held."""

    frame: int
    came_from: int
    last: int
    seconds: float


@dataclass(frozen=True, slots=True)
class Change:
    """The last frame that changed a variable, at whose start the game is held."""

    variable: str
    before: str
    after: str
    held: Held


@dataclass(frozen=True, slots=True)
class Replayed:
    """Where a replay ended."""

    frame: int
    crashed: bool
    strayed: int | None


class Watched(Protocol):
    """Variables of the game, by their names."""

    async def whereabouts(self, expression: str) -> tuple[int, int]: ...

    async def show(self, expression: str) -> str: ...


@in_turn
async def start(
    probe: Probe,
    title_id: int,
    *,
    known: Path | None = None,
    interval: int = DEFAULT_INTERVAL,
    room: int = DEFAULT_ROOM,
) -> Started:
    """Records the game from the frame it is in."""
    began = time.perf_counter()
    reloader = await Reloader.attach(probe, title_id, known=known)
    image = reloader.started
    stay = ownership.of_the_process(image, Dwarf.read(image.path))
    ranges = b"".join(struct.pack("<II", *stretch) for stretch in stay)
    address = await reloader.lend(ranges)
    taken = await probe.start_recording(RecordingStartRequest(address, len(stay), interval, room))
    status = await probe.recording_status()
    return Started(status.first, taken, time.perf_counter() - began)


@in_turn
async def rewind(probe: Probe, *, frames: int = 0, to: int | None = None) -> Held:
    """Holds the game at the start of a recorded frame, or of the nearest when that one is
    not: the one so many frames before the frame it is in, or the one named."""
    began = time.perf_counter()
    status = await recorded(probe)
    now = (await probe.frame_control()).frame
    wanted = now - frames if to is None else to
    return await _go(probe, min(max(wanted, status.first), status.last), now, began)


@contextlib.asynccontextmanager
async def excursion(probe: Probe) -> AsyncIterator[int]:
    """Holds the game, which may then go anywhere in its recording. Afterwards takes it back
    to the frame it was in, which this gives, and lets it run if it did.

    That frame is kept as it is. Played again from an earlier one it could come out another:
    code reloaded in between now holds for the frames before it too."""
    async with turn(probe.connection), _excursion(probe) as now:
        yield now


@contextlib.asynccontextmanager
async def _excursion(probe: Probe) -> AsyncIterator[int]:
    await recorded(probe)
    crashed = await probe.crash_report() is not None
    free = not crashed and await probe.runs_freely()
    now = (await (probe.frame_control() if crashed else probe.pause())).frame
    if not crashed:
        with contextlib.suppress(RemoteError):
            await probe.keep_moment()
    try:
        yield now
    finally:
        await rewind(probe, to=now)
        if free:
            await probe.resume()


@in_turn
async def find_change(probe: Probe, variables: Watched, expression: str) -> Change:
    """Goes back to the last frame that changed a variable, before the frame the game is in."""
    began = time.perf_counter()
    status = await recorded(probe)
    crashed = await probe.crash_report() is not None
    if not crashed:
        await probe.pause()
    now = (await probe.frame_control()).frame
    place = await variables.whereabouts(expression)
    after, bits = await variables.show(expression), await probe.read_memory(*place)

    frame, changed = min(now, status.last), NOWHERE
    while changed == NOWHERE:
        if frame <= status.first:
            await probe.go_to_frame(min(now, status.last))
            raise RecordingError(
                f"{expression} has been {after} since frame {status.first}, where the "
                "recording starts"
            )
        moment = await probe.go_to_frame(frame, watch=place)
        if crashed and frame == now and await probe.read_memory(*place) != bits:
            changed = now
        else:
            changed = (await probe.recording_status()).changed
            after = await variables.show(expression)
        frame = moment
    held = await _go(probe, changed, now, began)
    return Change(expression, await variables.show(expression), after, held)


@in_turn
async def let_play(probe: Probe) -> FrameControlResponse:
    """Has the game run the rest of the recording, and then hold."""
    status = await recorded(probe)
    left = status.last + 1 - (await probe.frame_control()).frame
    return await probe.frame_control(FrameAction.STEP, left)


async def replay(probe: Probe) -> Replayed:
    """Plays the rest of the recording again, at the speed of the game, up to and with the
    frame that was the last, where the game may crash again."""
    progress = await let_play(probe)
    crashed = False
    while not crashed and not (progress.held and progress.to_run == 0):
        await asyncio.sleep(FRAME_POLL_SECONDS)
        progress = await probe.frame_control()
        crashed = await probe.crash_report() is not None
    frame = (await probe.frame_control()).frame
    strayed = (await probe.recording_status()).strayed
    return Replayed(frame, crashed, None if strayed == NOWHERE else strayed)


@in_turn
async def loop(probe: Probe, frames: int) -> Held:
    """Has the game replay the frames that lead to the one it is in, again and again."""
    began = time.perf_counter()
    status = await recorded(probe)
    now = min((await probe.frame_control()).frame, status.last)
    first = max(now - frames, status.first)
    if first >= now:
        raise RecordingError(f"no recorded frames lead to frame {now}")
    await probe.loop_frames(first, now)
    return Held(first, now, status.last, time.perf_counter() - began)


async def recorded(probe: Probe) -> RecordingStatusResponse:
    """What there is of the recording, or RecordingError when there is none."""
    status = await probe.recording_status()
    if status.mode is RecorderMode.OFF:
        raise RecordingError("the game is not being recorded; start recording it first")
    return status


async def _go(probe: Probe, frame: int, now: int, began: float) -> Held:
    await probe.go_to_frame(frame)
    status = await probe.recording_status()
    return Held(frame, now, status.last, time.perf_counter() - began)


def describe_start(started: Started) -> str:
    return (
        f"recording from frame {started.frame}, in {_mebibytes(started.room)} MiB "
        f"(started in {_milliseconds(started.seconds)})"
    )


def describe_status(status: RecordingStatusResponse) -> str:
    if status.mode is RecorderMode.OFF:
        return "the game is not being recorded"
    lines = [
        f"{'recording' if status.mode is RecorderMode.RECORDS else 'replaying'}: frames "
        f"{status.first} to {status.last}, {_seconds_of(status.last - status.first)} at 60 fps",
        f"room  {_mebibytes(status.used)} of {_mebibytes(status.room)} MiB for "
        f"{status.moments} moments",
    ]
    if status.loops:
        lines.append(f"the loop has started again {status.loops} times")
    if status.strayed != NOWHERE:
        lines.append(_strayed(status.strayed))
    return "\n".join(lines)


def describe_held(held: Held) -> str:
    back, ahead = held.came_from - held.frame, held.last - held.frame
    moved = f"{back} back" if back >= 0 else f"{-back} ahead"
    return (
        f"held at frame {held.frame}, {moved}, with {ahead} more recorded "
        f"({_milliseconds(held.seconds)})"
    )


def describe_change(change: Change) -> str:
    return (
        f"frame {change.held.frame} changes {change.variable} from {change.before} to "
        f"{change.after}\n{describe_held(change.held)}"
    )


def describe_replay(done: Replayed) -> str:
    end = "crashed in" if done.crashed else "held at"
    lines = [f"{end} frame {done.frame}"]
    if done.strayed is not None:
        lines.append(_strayed(done.strayed))
    return "\n".join(lines)


def describe_loop(looping: Held) -> str:
    return f"replaying frames {looping.frame} to {looping.came_from - 1} again and again"


def _strayed(frame: int) -> str:
    return (
        f"the replay strayed at frame {frame}: the game asked for the time or the input "
        "another way than when it was recorded"
    )


def _seconds_of(frames: int) -> str:
    return f"{frames * REFRESH_SECONDS:.1f} s"


def _milliseconds(seconds: float) -> str:
    return f"{seconds * 1000:.0f} ms"


def _mebibytes(size: int) -> str:
    return f"{size / MEBIBYTE:.1f}"
