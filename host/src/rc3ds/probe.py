from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator, Sequence

from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.messages import (
    CrashKind,
    CrashReportRequest,
    CrashReportResponse,
    CrashResumeRequest,
    CrashResumeResponse,
    ErrorCode,
    FrameAction,
    FrameControlRequest,
    FrameControlResponse,
    FramesReadRequest,
    FramesReadResponse,
    GameRestartRequest,
    GameRestartResponse,
    HelloResponse,
    InputPlayRequest,
    InputPlayResponse,
    InputStatusRequest,
    InputStatusResponse,
    InputStep,
    LiveInfoRequest,
    LiveInfoResponse,
    LogReadRequest,
    LogReadResponse,
    MemoryCopy,
    MemoryDigestRequest,
    MemoryDigestResponse,
    MemoryPatchRequest,
    MemoryPatchResponse,
    MemoryReadRequest,
    MemoryReadResponse,
    MemoryReserveRequest,
    MemoryReserveResponse,
    MemoryStatusRequest,
    MemoryStatusResponse,
    MemoryWriteRequest,
    MemoryWriteResponse,
    MetricsReadRequest,
    MetricsReadResponse,
    PacedFrame,
    ProbeStopRequest,
    ProbeStopResponse,
    ProfileStartRequest,
    ProfileStartResponse,
    ProfileStopRequest,
    ProfileStopResponse,
    RecordingGoRequest,
    RecordingGoResponse,
    RecordingKeepRequest,
    RecordingKeepResponse,
    RecordingStartRequest,
    RecordingStartResponse,
    RecordingStatusRequest,
    RecordingStatusResponse,
    RecordingStopRequest,
    RecordingStopResponse,
    SlowestFrameRequest,
    SlowestFrameResponse,
    StateReadRequest,
    StateReadResponse,
    StopsGoOnRequest,
    StopsGoOnResponse,
    StopsSetRequest,
    StopsSetResponse,
    StopsStatusRequest,
    StopsStatusResponse,
)
from rc3ds.screenshot import Mirror, Negative, Screenshot
from rc3ds.sd_card import SdCard
from rc3ds.turns import in_turn

REFRESH_SECONDS = 1 / 60
INPUT_POLL_SECONDS = (0.005, 0.25)
"""The shortest and longest pause between two looks at input still playing."""
INPUT_STALL_SECONDS = 2.0
"""How long a game may read no input while its frames go by, which may be on a loading screen."""
FRAMES_WITHOUT_INPUT = 30
"""How many frames go by at least before that: a game reads none in the middle of a long one."""
FRAME_POLL_SECONDS = 0.005
FRAME_STALL_SECONDS = 10.0
"""How long a game may stay in one frame, such as one that loads or works out something."""
CRASH_LOOK_SECONDS = 0.1
"""How long a frame may take before the game is asked whether it crashed."""
MAIN_LOOP_SECONDS = 10.0
"""How long a game may take to load before it first calls aptMainLoop."""
RUNS_FREELY = 0xFFFFFFFF
"""to_run while the game runs without a step to finish."""
MOST_FRAMES_A_STEP = RUNS_FREELY - 1
MOST_FRAMES_BEFORE_A_PICTURE = 60
"""The longest step whose end the console waits for before it reads the screens."""
MOST_BYTES_A_READ = 65536
MOST_BYTES_A_WRITE = MOST_BYTES_A_READ - 4
HELD_INPUT = "the game is paused, so they play on the frames it steps"
NO_GAME_RUNS = "no game runs: the agent answers already"


class InputStalledError(Exception):
    """The game stopped reading input before the steps were played."""


class FrameStalledError(Exception):
    """The game started no frame for a while before it reached the hold asked for."""


class Probe(SdCard):
    """The operations a game that links the probe offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        super().__init__(connection)
        self._client_name = client_name
        self._tells_the_pace = True
        """Probes before 0.5.0 only tell how long each frame took."""

    @property
    def connection(self) -> Connection:
        return self._connection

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

    async def read_metrics(self, cursor: int = 0) -> FramesReadResponse:
        """The frames the game timed from cursor on, up to the last 1024.

        start is later than cursor when older frames were overwritten, and
        next is the cursor for the frames that follow.
        """
        if self._tells_the_pace:
            try:
                return await self._connection.request(FramesReadRequest(cursor), FramesReadResponse)
            except RemoteError as error:
                if error.code is not ErrorCode.UNKNOWN_TYPE:
                    raise
                self._tells_the_pace = False
        taken = await self._connection.request(MetricsReadRequest(cursor), MetricsReadResponse)
        frames = (
            PacedFrame(each.frame_us, each.cpu_us, each.gpu_us, each.held, due=0, took=0)
            for each in taken.frames
        )
        return FramesReadResponse(taken.start, taken.next, tuple(frames))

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

    @in_turn
    async def pause(self, stall_seconds: float = FRAME_STALL_SECONDS) -> FrameControlResponse:
        """Holds the game at the start of its next frame; returns once it holds there."""
        return await self._until_held(await self.frame_control(FrameAction.PAUSE), stall_seconds)

    @in_turn
    async def step(
        self, frames: int = 1, stall_seconds: float = FRAME_STALL_SECONDS, *, hurry: bool = False
    ) -> FrameControlResponse:
        """Runs frames frames from where the game is, then returns once it holds again. In a
        hurry, those that it recorded do not wait for the display.

        Input played meanwhile is read once a frame, so the same input and steps
        from the same frame give the same frames.
        """
        if not 1 <= frames <= MOST_FRAMES_A_STEP:
            raise ValueError(f"a step runs 1 to {MOST_FRAMES_A_STEP} frames, not {frames}")
        action = FrameAction.HURRY if hurry else FrameAction.STEP
        return await self._until_held(await self.frame_control(action, frames), stall_seconds)

    async def look_and_step(self, frames: int, mirror: Mirror) -> Negative:
        """Takes a picture of both screens once the game holds, and has it run frames frames
        more, in a hurry, while the picture comes. Without any, it only takes the picture."""
        if not frames or frames > MOST_FRAMES_BEFORE_A_PICTURE:
            negative = await mirror.take(self._connection)
            if frames:
                await self.step(frames, hurry=True)
            return negative
        steps: list[asyncio.Task[FrameControlResponse]] = []

        def step() -> None:
            order = FrameControlRequest(FrameAction.HURRY, frames)
            steps.append(self._connection.post(order, FrameControlResponse))

        negative = await mirror.take(self._connection, then=step)
        await asyncio.gather(*steps)
        return negative

    async def wait_for_main_loop(self, timeout: float = MAIN_LOOP_SECONDS) -> None:
        """Returns once the game has run its first frame, where it copies the values it
        watches: it holds there, or has started a second frame. Raises FrameStalledError
        when it crashes before that."""
        started = time.monotonic()
        while not ((status := await self.frame_control()).held or status.frame > 0):
            waited = time.monotonic() - started
            if waited > CRASH_LOOK_SECONDS and await self.crash_report() is not None:
                raise FrameStalledError("the game crashed in its first frame")
            if waited >= timeout:
                raise FrameStalledError(f"the game did not reach its main loop in {timeout:g} s")
            await asyncio.sleep(FRAME_POLL_SECONDS)

    async def runs_freely(self) -> bool:
        """False while the game is paused or finishing a step, when input waits for steps."""
        return (await self.frame_control()).to_run == RUNS_FREELY

    @in_turn
    async def resume(self) -> FrameControlResponse:
        return await self.frame_control(FrameAction.RUN)

    async def _until_held(
        self, status: FrameControlResponse, stall_seconds: float
    ) -> FrameControlResponse:
        """Raises FrameStalledError when the game starts no frame for stall_seconds,
        as a game in a loading screen or hung does, or crashes."""
        frame, progressed = status.frame, time.monotonic()
        while not (status.held and status.to_run == 0):
            if status.to_run == RUNS_FREELY:
                raise FrameStalledError("the game was set to run freely before it held")
            waited = time.monotonic() - progressed
            if waited > CRASH_LOOK_SECONDS and await self.crash_report() is not None:
                raise FrameStalledError(f"the game crashed in frame {status.frame}")
            if waited > stall_seconds:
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

    async def wait_for_input(
        self,
        stall_seconds: float = INPUT_STALL_SECONDS,
        frame_seconds: float = FRAME_STALL_SECONDS,
    ) -> None:
        """Returns once every step has played and the game has started the frame after the
        last, where it copies the values it watches, so a read of its state shows the input.

        Raises InputStalledError when the game crashes before that, reads no input for
        stall_seconds of frames that go by, or stays in one for frame_seconds.
        """
        status = await self.input_status()
        scans, progressed = status.scans, time.monotonic()
        while status.remaining_frames:
            if time.monotonic() - progressed > CRASH_LOOK_SECONDS:
                stalled = await self._reads_no_input(scans, stall_seconds, frame_seconds)
                if stalled is not None:
                    left = status.remaining_frames
                    frames = "1 frame" if left == 1 else f"{left} frames"
                    raise InputStalledError(f"{stalled}, with {frames} of input left")
            else:
                await asyncio.sleep(input_pause(status.remaining_frames))
            status = await self.input_status()
            if status.scans != scans:
                scans, progressed = status.scans, time.monotonic()
        await self._frame_after((await self.frame_control()).frame, frame_seconds)

    async def _reads_no_input(
        self, scans: int, stall_seconds: float, frame_seconds: float
    ) -> str | None:
        """Why the game reads no input, or None once it has read some again."""
        first = frame = (await self.frame_control()).frame
        began = entered = time.monotonic()
        while (await self.input_status()).scans == scans:
            if await self.crash_report() is not None:
                return "the game crashed"
            now, status = time.monotonic(), await self.frame_control()
            if status.held:
                return "the game is held"
            if status.frame != frame:
                frame, entered = status.frame, now
            if frame - first >= FRAMES_WITHOUT_INPUT and now - began > stall_seconds:
                return f"the game read no input for {stall_seconds:g} s"
            if now - entered > frame_seconds:
                return f"the game has been in frame {frame} for {frame_seconds:g} s"
            await asyncio.sleep(CRASH_LOOK_SECONDS)
        return None

    async def plays_out_input(self, frame_seconds: float = FRAME_STALL_SECONDS) -> bool:
        """Waits for the input as wait_for_input does. False when the game is held, maybe by
        another program and in the middle of it: what is left plays on the frames it steps."""
        if not await self.runs_freely():
            return False
        try:
            await self.wait_for_input(frame_seconds=frame_seconds)
        except (InputStalledError, FrameStalledError):
            if await self.runs_freely():
                raise
            return False
        return True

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

    async def resume_after_crash(self) -> None:
        """Makes a crashed game go on from the start of the frame that crashed."""
        await self._connection.request(CrashResumeRequest(), CrashResumeResponse)

    async def live_info(self) -> LiveInfoResponse:
        """What a host needs to know to change the game while it runs."""
        return await self._connection.request(LiveInfoRequest(), LiveInfoResponse)

    async def read_memory(self, address: int, size: int) -> bytes:
        parts = await asyncio.gather(
            *(
                self._connection.post(MemoryReadRequest(at, length), MemoryReadResponse)
                for at, length in _parts(address, size, MOST_BYTES_A_READ)
            )
        )
        return b"".join(part.data for part in parts)

    async def write_memory(self, address: int, data: bytes) -> None:
        """Writes memory that the game itself may write, at once, whatever it is doing."""
        await asyncio.gather(
            *(
                self._connection.post(
                    MemoryWriteRequest(at, data[at - address : at - address + length]),
                    MemoryWriteResponse,
                )
                for at, length in _parts(address, len(data), MOST_BYTES_A_WRITE)
            )
        )

    async def digest_memory(self, address: int, size: int) -> int:
        """The CRC-32 of a range of the game's memory."""
        response = await self._connection.request(
            MemoryDigestRequest(address, size), MemoryDigestResponse
        )
        return response.crc32

    async def reserve_memory(self, size: int) -> int:
        """Takes memory that code may run from out of the game's heap, until it ends."""
        response = await self._connection.request(MemoryReserveRequest(size), MemoryReserveResponse)
        return response.address

    async def patch_memory(self, copies: Sequence[MemoryCopy]) -> None:
        """Copies ranges of the game's memory over others, all between two of its frames."""
        await self._connection.request(MemoryPatchRequest(tuple(copies)), MemoryPatchResponse)

    async def restart_game(self, request: GameRestartRequest) -> None:
        """Has the game's main end and run again; live_info tells when it has."""
        await self._connection.request(request, GameRestartResponse)

    async def start_recording(self, request: RecordingStartRequest) -> int:
        """Records the game from now on. Returns how many bytes the recording may take."""
        return (await self._connection.request(request, RecordingStartResponse)).room

    @in_turn
    async def stop_recording(self) -> None:
        await self._connection.request(RecordingStopRequest(), RecordingStopResponse)

    async def recording_status(self) -> RecordingStatusResponse:
        return await self._connection.request(RecordingStatusRequest(), RecordingStatusResponse)

    async def keep_moment(self) -> None:
        """Keeps the frame that the recorded game is held at, to come back to it as it is."""
        await self._connection.request(RecordingKeepRequest(), RecordingKeepResponse)

    async def go_to_frame(
        self,
        frame: int,
        *,
        watch: tuple[int, int] = (0, 0),
        stall_seconds: float = FRAME_STALL_SECONDS,
    ) -> int:
        """Takes the game to the start of a recorded frame and returns once it holds there.

        It replays the frames from the one this returns. With watch, an address and a size,
        that is an earlier one, and the recording's status then tells which of the frames
        replayed changed what lies there.
        """
        moment = await self.send_to_frame(frame, watch)
        await self._until_held(await self.frame_control(), stall_seconds)
        return moment

    async def send_to_frame(self, frame: int, watch: tuple[int, int] = (0, 0)) -> int:
        """What go_to_frame does, without waiting: the game is there already when this returns
        that very frame."""
        request = RecordingGoRequest(frame, 0, *watch)
        return (await self._connection.request(request, RecordingGoResponse)).moment

    async def loop_frames(self, first: int, until: int) -> None:
        """Has the game replay the frames from first up to until, not included, again and
        again."""
        await self._connection.request(RecordingGoRequest(first, until, 0, 0), RecordingGoResponse)

    async def slowest_frame(self, first: int, last: int) -> SlowestFrameResponse:
        """Of the frames recorded from first to last, the one that kept the CPU busy for
        longest."""
        return await self._connection.request(
            SlowestFrameRequest(first, last), SlowestFrameResponse
        )

    async def start_profile(
        self, room: int, watch: tuple[int, int] = (0, 0)
    ) -> ProfileStartResponse:
        """Has the probe note what the hooks tell it, from the next frame on, and the changes
        of the memory whose address and size watch gives."""
        return await self._connection.request(
            ProfileStartRequest(room, *watch), ProfileStartResponse
        )

    async def stop_profile(self) -> ProfileStopResponse:
        return await self._connection.request(ProfileStopRequest(), ProfileStopResponse)

    async def set_stops(self, request: StopsSetRequest) -> StopsSetResponse:
        """Tells where a game that is held or stopped stops next."""
        return await self._connection.request(request, StopsSetResponse)

    async def stops_status(self, wait_ms: int = 0) -> StopsStatusResponse:
        """Where the game is stopped, once it is or that time has passed."""
        return await self._connection.request(StopsStatusRequest(wait_ms), StopsStatusResponse)

    async def go_on(self) -> None:
        """Lets a game that is stopped in the middle of a frame go on."""
        await self._connection.request(StopsGoOnRequest(), StopsGoOnResponse)

    async def screenshot(self, mirror: Mirror | None = None) -> Screenshot:
        """Both screens as they show now. A mirror spares it what did not change since the one
        before that it was given to."""
        return await (mirror or Mirror()).look(self._connection)


def _parts(address: int, size: int, most: int) -> Iterator[tuple[int, int]]:
    for offset in range(0, size, most):
        yield address + offset, min(most, size - offset)


def input_pause(remaining_frames: int) -> float:
    """About as long as the frames after the current one take at 60 fps, so a long input
    is not polled every few milliseconds and a short one is seen to end soon after it does."""
    shortest, longest = INPUT_POLL_SECONDS
    return min(max((remaining_frames - 1) * REFRESH_SECONDS, shortest), longest)
