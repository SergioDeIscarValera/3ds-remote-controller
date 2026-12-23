"""A console that records the debugger's test game and goes back in it: a probe without a
network, whose game runs on an emulated processor."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from unicorn import UC_HOOK_CODE, UcError
from unicorn.arm_const import (
    UC_ARM_REG_CPSR,
    UC_ARM_REG_D0,
    UC_ARM_REG_FPSCR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_SP,
)

from rc3ds.connection import RemoteError
from rc3ds.image import Image
from rc3ds.probe import RUNS_FREELY
from rc3ds.protocol.messages import (
    CrashKind,
    CrashReportResponse,
    ErrorCode,
    FrameAction,
    FrameControlResponse,
    LiveInfoResponse,
    MemoryCopy,
    RecorderMode,
    RecordingStatusResponse,
    StopsSetRequest,
    StopsSetResponse,
    StopsStatusResponse,
)
from tests.machine import HEAP, HEAP_SIZE, ISLANDS, ISLANDS_SIZE, Machine

GAME = Path(__file__).parent / "data" / "debug" / "game.elf"
ROOM = HEAP + 0x40000
_STACK = (HEAP, 0x8000)
_HERE = HEAP + 0x20000
_REGISTERS_AT = HEAP + 0x30000
_SHOWN = struct.Struct("<17I128sI")
_LEFT_BY_THE_PROBE = 0xDEADBEEF
_FRAMES_A_LOOK = 40
_INTERVAL = 4
_MOST_INSTRUCTIONS = 1_000_000
_MOST_FRAMES = 1000
_CORE = [UC_ARM_REG_R0 + index for index in range(13)]


@dataclass(frozen=True)
class State:
    """What the game is at an instruction."""

    core: tuple[int, ...]
    doubles: bytes
    fpscr: int

    @property
    def pc(self) -> int:
        return self.core[15]


@dataclass(frozen=True)
class Pass:
    place: int = 0
    frame: int = 0
    passes: int = 0


@dataclass
class StopsOrder:
    """What device/probe/src/stops.c does."""

    legs: list[tuple[int, int]] = field(default_factory=list)
    wanted: int = 0
    stops_at_wanted: bool = False
    ranges: list[tuple[int, int]] = field(default_factory=list)
    seen: list[bytes] = field(default_factory=list)
    changed: int = 0
    frame: int = 0
    passes: dict[int, int] = field(default_factory=dict)
    here: Pass = Pass()
    before: Pass = Pass()
    last: Pass = Pass()

    def starts_frame(self, frame: int, watched: list[bytes]) -> bool:
        stops = self._sees_a_change(watched)
        self.frame = frame
        self.passes = {}
        return stops

    def comes_by(self, place: int, watched: list[bytes]) -> bool:
        stops = self._sees_a_change(watched)
        self.passes[place] = self.passes.get(place, 0) + 1
        now = Pass(place, self.frame, self.passes[place])
        if self.legs:
            stops = self._goes_along(place)
        else:
            stops = stops or (self.stops_at_wanted and place <= self.wanted)
        if stops:
            self.here = now
        elif place <= self.wanted:
            self.before = now
        self.last = now
        return stops

    def _sees_a_change(self, watched: list[bytes]) -> bool:
        changed = [index for index, data in enumerate(watched, 1) if data != self.seen[index - 1]]
        if not changed:
            return False
        self.seen, self.changed, self.before = watched, changed[-1], self.last
        return not self.legs and self.stops_at_wanted

    def _goes_along(self, place: int) -> bool:
        wanted, passes = self.legs[0]
        if place != wanted:
            return False
        if passes > 1:
            self.legs[0] = (wanted, passes - 1)
            return False
        if len(self.legs) == 1:
            self.legs = [(0, 0)]
            return True
        self.legs.pop(0)
        return False


class RecordedGame(Machine):
    """Stands for a Probe whose game is recorded and held in its first frame."""

    def __init__(self, image: Image, crash_at: int = -1, lost_at: int = -1) -> None:
        super().__init__(image)
        self.write(self.address("crash_at"), struct.pack("<i", crash_at))
        self.write(self.address("lost_at"), struct.pack("<i", lost_at))
        self.loop = self.address("aptMainLoop")
        self.crashes = self.address("abort")
        self._writable = next(each for each in image.segments if each.writable)
        self._order = StopsOrder()
        self._frame = -1
        self._last = -1
        self._changed = RUNS_FREELY
        self._to_run = 0
        self._held = self._stopped = self._crashed = False
        self._moments: dict[int, tuple[Any, bytes, bytes]] = {}
        self._event: int | None = None
        for address in (self.loop, self.crashes, _HERE):
            self._cpu.hook_add(UC_HOOK_CODE, self._comes_to, None, address, address)
        self._cpu.reg_write(UC_ARM_REG_SP, _STACK[0] + _STACK[1])
        self._cpu.reg_write(UC_ARM_REG_LR, HEAP + HEAP_SIZE - 0x1000)
        self._cpu.reg_write(UC_ARM_REG_PC, self.address("main"))
        self._run()
        self.loop_starts = self.state.core[14]

    @property
    def state(self) -> State:
        core = tuple(map(self._cpu.reg_read, [*_CORE, UC_ARM_REG_SP, UC_ARM_REG_LR]))
        pc, cpsr = self._cpu.reg_read(UC_ARM_REG_PC), self._cpu.reg_read(UC_ARM_REG_CPSR)
        doubles = [self._cpu.reg_read(UC_ARM_REG_D0 + index) for index in range(16)]
        fpscr = self._cpu.reg_read(UC_ARM_REG_FPSCR)
        return State((*core, pc, cpsr), struct.pack("<16Q", *doubles), fpscr)

    def trace(self, frames: int) -> Iterator[tuple[int, State]]:
        """Each instruction of the next frames as it is about to run, and its frame."""
        last = self._frame + frames
        self._return(1)
        while self._frame < last:
            yield self._frame, self.state
            self._event = None
            self._cpu.emu_start(self._cpu.reg_read(UC_ARM_REG_PC), 0, count=1)
            if self._cpu.reg_read(UC_ARM_REG_PC) == self.loop:
                self._frame += 1
                self._return(1)

    async def live_info(self) -> LiveInfoResponse:
        return LiveInfoResponse(0, ISLANDS, ISLANDS_SIZE, 0, self.loop_starts, 0, 0, 0)

    async def recording_status(self) -> RecordingStatusResponse:
        mode = RecorderMode.RECORDS if self._frame == self._last else RecorderMode.REPLAYS
        return RecordingStatusResponse(mode, 0, self._last, RUNS_FREELY, self._changed, 0, 0, 0, 0)

    async def crash_report(self) -> CrashReportResponse | None:
        self._run()
        if not self._crashed:
            return None
        core = self.state.core
        registers = {f"r{index}": core[index] for index in range(13)}
        aborted = core[15] == self.crashes
        return CrashReportResponse(
            kind=CrashKind.ABORT if aborted else CrashKind.DATA_ABORT,
            fault_address=0,
            status=0,
            **registers,
            sp=core[13],
            lr=core[14],
            pc=core[14] - 4 if aborted else core[15],
            cpsr=core[16],
            message="abort() called" if aborted else "",
            stack=b"",
        )

    async def frame_control(
        self, action: FrameAction = FrameAction.STATUS, frames: int = 0
    ) -> FrameControlResponse:
        if action is FrameAction.STEP:
            self._to_run = frames
        elif action is FrameAction.PAUSE:
            self._to_run = 0
        elif action is FrameAction.RUN:
            self._to_run = RUNS_FREELY
        else:
            self._run()
        return FrameControlResponse(self._held, self._frame, self._to_run)

    async def pause(self) -> FrameControlResponse:
        await self.frame_control(FrameAction.PAUSE)
        return await self.frame_control()

    async def resume(self) -> FrameControlResponse:
        return await self.frame_control(FrameAction.RUN)

    async def runs_freely(self) -> bool:
        return self._to_run == RUNS_FREELY

    async def step(self, frames: int) -> FrameControlResponse:
        await self.frame_control(FrameAction.STEP, frames)
        while not self._waits:
            self._run()
        return await self.frame_control()

    async def send_to_frame(self, frame: int) -> int:
        if not self._moments:
            raise RemoteError(ErrorCode.INVALID_STATE, "the frame is not recorded")
        moment = max(each for each in self._moments if each <= frame)
        context, data, stack = self._moments[moment]
        self._cpu.context_restore(context)
        self.write(self._writable.address, data)
        self.write(_STACK[0], stack)
        self._stopped = self._crashed = False
        self._frame, self._held, self._to_run = moment, True, frame - moment
        return moment

    async def go_to_frame(self, frame: int, *, watch: tuple[int, int] = (0, 0)) -> int:
        if watch[1]:
            return await self._go_and_watch(frame, *watch)
        moment = await self.send_to_frame(frame)
        while not self._waits:
            self._run()
        return moment

    async def _go_and_watch(self, frame: int, address: int, size: int) -> int:
        """From a moment before the frame, to tell the last frame on the way that changed what
        lies at an address."""
        moment = max(each for each in self._moments if each < frame)
        await self.go_to_frame(moment)
        self._changed = RUNS_FREELY
        for number in range(moment, frame):
            before = self.read(address, size)
            await self.step(1)
            if self.read(address, size) != before:
                self._changed = number
        return moment

    async def keep_moment(self) -> None:
        assert self._held, "only a frame that the game is held at can be kept"
        assert self._to_run == 0
        self._keep()

    def drop_moments(self) -> None:
        """All but the first."""
        self._moments = {0: self._moments[0]}

    def forget(self) -> None:
        """Has it that the game was never recorded."""
        self._moments = {}

    async def host_left(self) -> None:
        """What the probe does once the connection ends."""
        self._order = StopsOrder()
        if self._stopped:
            await self.go_on()

    async def read_memory(self, address: int, size: int) -> bytes:
        return self.read(address, size)

    async def digest_memory(self, address: int, size: int) -> int:
        return zlib.crc32(self.read(address, size))

    async def write_memory(self, address: int, data: bytes) -> None:
        self.apply([(address, data)])

    async def patch_memory(self, copies: Sequence[MemoryCopy]) -> None:
        for copy in copies:
            self.apply([(copy.target, self.read(copy.source, copy.size))])

    async def set_stops(self, request: StopsSetRequest) -> StopsSetResponse:
        assert self._waits, "the game must be held or stopped before its stops change"
        self._order = StopsOrder(
            legs=self._pairs(request.path, request.legs),
            wanted=request.wanted,
            stops_at_wanted=bool(request.stops_at_wanted),
            ranges=self._pairs(request.watched, request.watched_count),
            frame=self._frame,
        )
        self._order.seen = self._watched
        return StopsSetResponse(_HERE, _REGISTERS_AT)

    async def stops_status(self, wait_ms: int = 0) -> StopsStatusResponse:
        self._run()
        here, before = self._order.here, self._order.before
        return StopsStatusResponse(
            self._stopped,
            here.place,
            here.frame,
            here.passes,
            before.place,
            before.frame,
            before.passes,
            self._order.changed,
        )

    async def go_on(self) -> None:
        assert self._stopped
        self._stopped = False
        self._take_back()

    def _pairs(self, address: int, count: int) -> list[tuple[int, int]]:
        return list(struct.iter_unpack("<II", self.read(address, 8 * count))) if count else []

    @property
    def _watched(self) -> list[bytes]:
        return [self.read(*each) for each in self._order.ranges]

    @property
    def _waits(self) -> bool:
        return self._stopped or self._crashed or (self._held and self._to_run == 0)

    def _comes_to(self, cpu: object, address: int, size: int, context: object) -> None:
        self._event = address
        self._cpu.emu_stop()

    def _run(self) -> None:
        """Up to where the game waits, or for some frames."""
        until = self._frame + _FRAMES_A_LOOK
        while not self._waits and self._frame < until:
            if self._held:
                self._held = False
                self._to_run -= self._to_run != RUNS_FREELY
                self._return(1)
            self._event = None
            try:
                self._cpu.emu_start(self.state.pc, 0, count=_MOST_INSTRUCTIONS)
            except UcError:
                self._event = self.crashes
            if self._event == self.loop:
                self._starts_frame()
            elif self._event == _HERE:
                self._comes_by()
            elif self._event == self.crashes:
                self._crashed = True
            else:
                raise AssertionError(f"the game is lost at {self.state.pc:#010x}")

    def _starts_frame(self) -> None:
        self._frame += 1
        assert self._frame < _MOST_FRAMES, "the game ran on, and nobody stopped it"
        self._last = max(self._last, self._frame)
        if self._order.starts_frame(self._frame, self._watched):
            self._to_run = 0
        self._held = True
        if self._frame % _INTERVAL == 0:
            self._keep()

    def _keep(self) -> None:
        data = self.read(self._writable.address, self._writable.memory_size)
        self._moments[self._frame] = (self._cpu.context_save(), data, self.read(*_STACK))

    def _comes_by(self) -> None:
        if self._order.comes_by(self._cpu.reg_read(UC_ARM_REG_R0), self._watched):
            self._show()
            self._stopped = True
        else:
            self._return(_LEFT_BY_THE_PROBE)

    def _return(self, result: int) -> None:
        self._cpu.reg_write(UC_ARM_REG_R0, result)
        self._cpu.reg_write(UC_ARM_REG_PC, self._cpu.reg_read(UC_ARM_REG_LR))

    def _show(self) -> None:
        core = list(self.state.core)
        core[0], core[14] = struct.unpack("<II", self.read(core[13], 8))
        core[13] += 8
        core[15] = 0
        self.write(_REGISTERS_AT, _SHOWN.pack(*core, self.state.doubles, self.state.fpscr))

    def _take_back(self) -> None:
        *core, doubles, fpscr = _SHOWN.unpack(self.read(_REGISTERS_AT, _SHOWN.size))
        stack = self._cpu.reg_read(UC_ARM_REG_SP)
        self.write(stack, struct.pack("<II", core[0], core[14]))
        for index in range(1, 13):
            self._cpu.reg_write(UC_ARM_REG_R0 + index, core[index])
        for index, value in enumerate(struct.unpack("<16Q", doubles)):
            self._cpu.reg_write(UC_ARM_REG_D0 + index, value)
        self._cpu.reg_write(UC_ARM_REG_FPSCR, fpscr)
        self._cpu.reg_write(UC_ARM_REG_CPSR, core[16])
        self._return(_LEFT_BY_THE_PROBE)
