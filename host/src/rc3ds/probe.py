from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from rc3ds import lz4
from rc3ds.connection import Connection
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import MAX_PAYLOAD
from rc3ds.protocol.messages import (
    CrashKind,
    CrashReportRequest,
    CrashReportResponse,
    FrameAction,
    FrameControlRequest,
    FrameControlResponse,
    HelloResponse,
    InputPlayRequest,
    InputPlayResponse,
    InputStatusRequest,
    InputStatusResponse,
    InputStep,
    LogReadRequest,
    LogReadResponse,
    MemoryStatusRequest,
    MemoryStatusResponse,
    MetricsReadRequest,
    MetricsReadResponse,
    PixelFormat,
    ProbeStopRequest,
    ProbeStopResponse,
    ScreenshotEncoding,
    ScreenshotReadRequest,
    ScreenshotReadResponse,
    ScreenshotRequest,
    ScreenshotResponse,
    StateReadRequest,
    StateReadResponse,
)
from rc3ds.screens import Image, pixel_size, screen_image, stack, undo_difference

SCREENSHOT_CHUNK_SIZE = MAX_PAYLOAD
REFRESH_SECONDS = 1 / 60
INPUT_POLL_SECONDS = (0.005, 0.25)
"""The shortest and longest pause between two looks at input still playing."""
INPUT_STALL_SECONDS = 2.0
FRAME_POLL_SECONDS = 0.005
FRAME_STALL_SECONDS = 2.0
MAIN_LOOP_SECONDS = 10.0
"""How long a game may take to load before it first calls aptMainLoop."""
RUNS_FREELY = 0xFFFFFFFF
"""to_run while the game runs without a step to finish."""
MOST_FRAMES_A_STEP = RUNS_FREELY - 1
HELD_INPUT = "the game is paused, so they play on the frames it steps"

Screen = Literal["both", "top", "bottom"]


class InputStalledError(Exception):
    """The game stopped reading input before the steps were played."""


class FrameStalledError(Exception):
    """The game started no frame for a while before it reached the hold asked for."""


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


class Probe:
    """The operations a game that links the probe offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        self._connection = connection
        self._client_name = client_name

    async def hello(self) -> HelloResponse:
        return await self._connection.hello(self._client_name)

    async def stop(self) -> None:
        """Makes the game leave its main loop; one the agent launched then returns to it."""
        await self._connection.request(ProbeStopRequest(), ProbeStopResponse)

    async def read_log(self, cursor: int = 0) -> LogReadResponse:
        """The game's stdout and stderr from cursor on, as much as one reply holds.

        start is later than cursor when the bytes in between were overwritten, or
        when cursor belongs to an earlier run of the game.
        """
        return await self._connection.request(LogReadRequest(cursor), LogReadResponse)

    async def read_metrics(self, cursor: int = 0) -> MetricsReadResponse:
        """The frames the game timed from cursor on, up to the last 1024.

        start is later than cursor when older frames were overwritten, and
        next is the cursor for the frames that follow.
        """
        return await self._connection.request(MetricsReadRequest(cursor), MetricsReadResponse)

    async def memory_status(self) -> MemoryStatusResponse:
        return await self._connection.request(MemoryStatusRequest(), MemoryStatusResponse)

    async def read_state(self) -> StateReadResponse:
        """The values the game watches, as they were at the start of the last frame."""
        return await self._connection.request(StateReadRequest(), StateReadResponse)

    async def frame_control(
        self, action: FrameAction = FrameAction.STATUS, frames: int = 0
    ) -> FrameControlResponse:
        return await self._connection.request(
            FrameControlRequest(action, frames), FrameControlResponse
        )

    async def pause(self, stall_seconds: float = FRAME_STALL_SECONDS) -> FrameControlResponse:
        """Holds the game at the start of its next frame; returns once it holds there."""
        return await self._until_held(await self.frame_control(FrameAction.PAUSE), stall_seconds)

    async def step(
        self, frames: int = 1, stall_seconds: float = FRAME_STALL_SECONDS
    ) -> FrameControlResponse:
        """Runs frames frames from where the game is, then returns once it holds again.

        Input played meanwhile is read once a frame, so the same input and steps
        from the same frame give the same frames.
        """
        if not 1 <= frames <= MOST_FRAMES_A_STEP:
            raise ValueError(f"a step runs 1 to {MOST_FRAMES_A_STEP} frames, not {frames}")
        return await self._until_held(
            await self.frame_control(FrameAction.STEP, frames), stall_seconds
        )

    async def wait_for_main_loop(self, timeout: float = MAIN_LOOP_SECONDS) -> None:
        """Returns once the game has run its first frame, where it copies the values it
        watches: it holds there, or has started a second frame."""
        deadline = time.monotonic() + timeout
        while not ((status := await self.frame_control()).held or status.frame > 0):
            if time.monotonic() >= deadline:
                raise FrameStalledError(f"the game did not reach its main loop in {timeout:g} s")
            await asyncio.sleep(FRAME_POLL_SECONDS)

    async def runs_freely(self) -> bool:
        """False while the game is paused or finishing a step, when input waits for steps."""
        return (await self.frame_control()).to_run == RUNS_FREELY

    async def resume(self) -> FrameControlResponse:
        return await self.frame_control(FrameAction.RUN)

    async def _until_held(
        self, status: FrameControlResponse, stall_seconds: float
    ) -> FrameControlResponse:
        """Raises FrameStalledError when the game starts no frame for stall_seconds,
        as a game in a loading screen or hung does."""
        frame, progressed = status.frame, time.monotonic()
        while not (status.held and status.to_run == 0):
            if status.to_run == RUNS_FREELY:
                raise FrameStalledError("the game was set to run freely before it held")
            if time.monotonic() - progressed > stall_seconds:
                raise FrameStalledError(
                    f"the game started no frame for {stall_seconds:g} s, at frame {status.frame}"
                )
            await asyncio.sleep(FRAME_POLL_SECONDS)
            status = await self.frame_control()
            if status.frame != frame:
                frame, progressed = status.frame, time.monotonic()
        return status

    async def play_input(self, steps: Sequence[InputStep]) -> None:
        """Replaces any input still playing; no steps stops it."""
        await self._connection.request(InputPlayRequest(tuple(steps)), InputPlayResponse)

    async def input_status(self) -> InputStatusResponse:
        return await self._connection.request(InputStatusRequest(), InputStatusResponse)

    async def wait_for_input(self, stall_seconds: float = INPUT_STALL_SECONDS) -> None:
        """Returns once every step has played and the game has started the frame after the
        last, where it copies the values it watches, so a read of its state shows the input.

        Raises InputStalledError when the game reads no input for stall_seconds,
        which is what a game stuck in a loading screen or hung looks like.
        """
        status = await self.input_status()
        scans, progressed = status.scans, time.monotonic()
        while status.remaining_frames:
            if time.monotonic() - progressed > stall_seconds:
                raise InputStalledError(
                    f"the game read no input for {stall_seconds:g} s, "
                    f"with {status.remaining_frames} frames of input left"
                )
            await asyncio.sleep(input_pause(status.remaining_frames))
            status = await self.input_status()
            if status.scans != scans:
                scans, progressed = status.scans, time.monotonic()
        await self._frame_after((await self.frame_control()).frame, stall_seconds)

    async def _frame_after(self, frame: int, stall_seconds: float) -> None:
        """Returns once a frame after frame starts, or at once when the input crashed the game."""
        deadline = time.monotonic() + stall_seconds
        while (await self.frame_control()).frame <= frame:
            if await self.crash_report() is not None:
                return
            if time.monotonic() > deadline:
                raise FrameStalledError(f"the game started no frame for {stall_seconds:g} s")
            await asyncio.sleep(FRAME_POLL_SECONDS)

    async def crash_report(self) -> CrashReportResponse | None:
        """The game's first crash, or None while it has not crashed.

        A crashed game waits for the host to read this, then leaves after a
        stop or 30 s.
        """
        report = await self._connection.request(CrashReportRequest(), CrashReportResponse)
        return None if report.kind is CrashKind.NONE else report

    async def screenshot(
        self, encoding: ScreenshotEncoding = ScreenshotEncoding.LZ4_DELTA
    ) -> Screenshot:
        """Both screens as they show now."""
        layout = await self._connection.request(ScreenshotRequest(encoding), ScreenshotResponse)
        if layout.encoding is not encoding:
            raise ProtocolError(f"asked for {encoding.name}, received {layout.encoding.name}")
        top_size = _screen_size(layout.top_format, layout.top_width, layout.height)
        bottom_size = _screen_size(layout.bottom_format, layout.bottom_width, layout.height)
        parts: list[bytes] = []
        await self._connection.pipeline(
            (
                ScreenshotReadRequest(offset, SCREENSHOT_CHUNK_SIZE)
                for offset in range(0, layout.size, SCREENSHOT_CHUNK_SIZE)
            ),
            ScreenshotReadResponse,
            lambda chunk: parts.append(chunk.data),
        )
        received = b"".join(parts)
        if len(received) != layout.size:
            raise ProtocolError(f"expected {layout.size} bytes, received {len(received)}")
        pixels = _decode(received, encoding, top_size + bottom_size)
        top, bottom = pixels[:top_size], pixels[top_size:]
        if encoding is ScreenshotEncoding.LZ4_DELTA:
            top = undo_difference(top, pixel_size(layout.top_format))
            bottom = undo_difference(bottom, pixel_size(layout.bottom_format))
        return Screenshot(
            screen_image(top, layout.top_format, layout.top_width, layout.height),
            screen_image(bottom, layout.bottom_format, layout.bottom_width, layout.height),
            bool(layout.between_frames),
        )


def _decode(received: bytes, encoding: ScreenshotEncoding, size: int) -> bytes:
    if encoding is ScreenshotEncoding.LZ4_DELTA:
        return lz4.decompress(received, size)
    if len(received) != size:
        raise ProtocolError(f"a screenshot of {len(received)} bytes does not match its screens")
    return received


def _screen_size(pixel_format: PixelFormat, width: int, height: int) -> int:
    return width * height * pixel_size(pixel_format)


def input_pause(remaining_frames: int) -> float:
    """About as long as the frames after the current one take at 60 fps, so a long input
    is not polled every few milliseconds and a short one is seen to end soon after it does."""
    shortest, longest = INPUT_POLL_SECONDS
    return min(max((remaining_frames - 1) * REFRESH_SECONDS, shortest), longest)
