"""Has the probe stop a game in the middle of a frame, or note where the game comes by.

Where the game is to do so it finds a jump, to code that asks the probe. All that this takes
lies in memory of the game's, in one of several rooms: the game may be stopped in one while
the next one is laid out.
"""

from __future__ import annotations

import asyncio
import struct
import zlib
from collections.abc import Awaitable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from rc3ds import arm
from rc3ds.hooks import MOST_STOP_SIZE, Stops, lay_out_stops
from rc3ds.probe import MOST_FRAMES_A_STEP, Probe
from rc3ds.program import DebuggerError, Program
from rc3ds.protocol.messages import (
    AddressRange,
    CrashReportResponse,
    FrameAction,
    MemoryCopy,
    StopsSetRequest,
    StopsStatusResponse,
)
from rc3ds.relink import ISLAND_SIZE

MOST_STOPS = 256
MOST_LEGS = 64
MOST_RANGES = 8
MOST_WATCHED = 256
"""How many bytes the ranges that are watched may take together."""
_PAIR = struct.Struct("<II")
_ROOMS = 3
_ONE_ROOM = MOST_STOPS * MOST_STOP_SIZE + (MOST_LEGS + MOST_RANGES) * _PAIR.size
ROOM_SIZE = _ROOMS * _ONE_ROOM
"""How much of the game's memory all of it takes."""
_REGISTERS = struct.Struct("<17I128sI")
_PC = 15


class Leg(NamedTuple):
    """How many times the game comes by an address before the next leg."""

    address: int
    passes: int


class Pass(NamedTuple):
    """The game came by an address, for so many times since the frame started, or since the
    probe was asked if that was later."""

    address: int
    frame: int
    passes: int


@dataclass(frozen=True, slots=True)
class Registers:
    """r0 to r15 and cpsr, d0 to d15 and fpscr."""

    core: tuple[int, ...]
    doubles: bytes = bytes(128)
    fpscr: int = 0

    @property
    def pc(self) -> int:
        return self.core[_PC]


@dataclass(frozen=True, slots=True)
class Watch:
    """Memory to look at for changes wherever the game comes by any place, also by some that
    are there for nothing else."""

    ranges: Sequence[AddressRange]
    places: Iterable[int] = ()


@dataclass(frozen=True, slots=True)
class Sight:
    """What the probe tells of a game that it was asked to stop."""

    stop: Pass | None
    before: Pass | None
    """The last pass by a place that was wanted, or by any before the last change."""
    changed: AddressRange | None
    held_in: int | None
    """The frame that the game is held at the start of."""
    registers: Registers | None


@dataclass(frozen=True, slots=True)
class _Room:
    address: int
    islands: int
    free_islands: int


@dataclass(frozen=True, slots=True)
class _Order:
    """What the probe was asked last."""

    room: _Room = field(default_factory=lambda: _Room(0, 0, 0))
    stops: Stops = field(default_factory=lambda: Stops(b"", b"", (), (), (), ()))
    ranges: Sequence[AddressRange] = ()

    def passed(self, place: int, frame: int, passes: int) -> Pass | None:
        return Pass(self.stops.places[place - 1].address, frame, passes) if place else None


class Stopper:
    """Asks the probe of a recorded game to stop it, and lets it go on."""

    def __init__(self, probe: Probe, program: Program) -> None:
        self._probe = probe
        self._program = program
        self._rooms: list[_Room] = []
        self._order = _Order()
        self._stopped_in: _Room | None = None
        self._here = 0
        self._registers_at = 0
        self.loop = 0
        """Where the game goes on from aptMainLoop."""

    async def settle_in(self, room: int) -> None:
        """Takes ROOM_SIZE bytes of the game's memory at room for its own."""
        info = await self._probe.live_info()
        if not self._program.can_stop_at(info.loop):
            raise DebuggerError("the game's main loop is not where a debugger can stop it")
        free = info.islands_size // ISLAND_SIZE // _ROOMS
        self._rooms = [
            _Room(room + index * _ONE_ROOM, info.islands + index * free * ISLAND_SIZE, free)
            for index in range(_ROOMS)
        ]
        self.loop = info.loop
        await self.disarm()

    async def undo_what_was_left(self) -> None:
        """Takes out the jumps of a debugger that left without a word."""
        code = self._program.code
        if await self._probe.digest_memory(code.address, len(code.data)) == zlib.crc32(code.data):
            return
        running = await self._probe.read_memory(code.address, len(code.data))
        changed = self._program.jumps_out(running)
        room = self._rooms[0].address
        for start in range(0, len(changed), MOST_STOPS):
            some = changed[start : start + MOST_STOPS]
            words = struct.pack(f"<{len(some)}I", *map(self._program.instruction_at, some))
            await self._probe.write_memory(room, words)
            await self._probe.patch_memory(
                [
                    MemoryCopy(at, room + index * arm.WORD_SIZE, arm.WORD_SIZE)
                    for index, at in enumerate(some)
                ]
            )

    def requests(
        self,
        wanted: Iterable[int],
        path: Sequence[Leg] = (),
        *,
        stops: bool = False,
        watch: Watch | None = None,
    ) -> list[Awaitable[object]]:
        """The requests that have the game call the probe at the addresses wanted and at those
        of a path. It stops at the end of the path; without one at the first address wanted or
        once a change is seen, if stops is set. They are for a game that is stopped or held."""
        noted = [at for at in dict.fromkeys(wanted) if self._program.can_stop_at(at)]
        ranges = () if watch is None else tuple(watch.ranges)
        beside = () if watch is None else watch.places
        addresses = list(dict.fromkeys([*noted, *(leg.address for leg in path), *beside]))
        if len(addresses) > MOST_STOPS:
            raise DebuggerError(f"the game can have at most {MOST_STOPS} places to stop at")
        places = [self._program.stop_at(at) for at in addresses]
        taken = (self._order.room, self._stopped_in)
        room = next(each for each in self._rooms if each not in taken)
        laid_out = lay_out_stops(places, self._here, room.address, room.islands, room.free_islands)
        numbers = {address: number for number, address in enumerate(addresses, 1)}
        legs = b"".join(_PAIR.pack(numbers[leg.address], leg.passes) for leg in path)
        lists = legs + b"".join(_PAIR.pack(each.address, each.size) for each in ranges)
        path_at = room.address + len(laid_out.data)
        order = StopsSetRequest(
            path=path_at,
            legs=len(path),
            wanted=len(noted),
            watched=path_at + len(legs),
            watched_count=len(ranges),
            stops_at_wanted=int(stops),
        )
        copies = [*self._order.stops.take_out, *laid_out.put_in]
        self._order = _Order(room, laid_out, ranges)
        return [
            self._probe.write_memory(room.address, laid_out.data + lists),
            self._probe.write_memory(room.islands, laid_out.islands),
            self._probe.patch_memory(copies),
            self._probe.set_stops(order),
        ]

    async def disarm(self) -> None:
        """Has the game go by all places."""
        answer = await self._probe.set_stops(StopsSetRequest(0, 0, 0, 0, 0, 0))
        self._here, self._registers_at = answer.here, answer.registers

    async def take_out(self) -> None:
        """Gives the game its own code back."""
        await self.disarm()
        if self._order.stops.take_out:
            await self._probe.patch_memory(self._order.stops.take_out)
        self._order = _Order()

    def leaves(self) -> None:
        """The game is taken from where it is stopped to the start of a frame."""
        self._stopped_in = None

    async def let_go(self) -> None:
        """Runs the game with the frames as they were recorded, as long as they are."""
        if self._stopped_in is not None:
            self._stopped_in = None
            await self._probe.go_on()
        else:
            await self._probe.frame_control(FrameAction.STEP, MOST_FRAMES_A_STEP)

    async def look(self, wait_ms: int = 0) -> Sight:
        """What the game does, once it is stopped or has had some time for it."""
        status, control, registers = await asyncio.gather(
            self._probe.stops_status(wait_ms),
            self._probe.frame_control(),
            self._probe.read_memory(self._registers_at, _REGISTERS.size),
        )
        held = control.held and control.to_run == 0
        return self._sight(status, control.frame if held else None, registers)

    def _sight(self, status: StopsStatusResponse, held_in: int | None, registers: bytes) -> Sight:
        stop = None
        if status.stopped:
            stop = self._order.passed(status.place, status.frame, status.passes)
            self._stopped_in = self._order.room
        return Sight(
            stop=stop,
            before=self._order.passed(
                status.before_place, status.before_frame, status.before_passes
            ),
            changed=self._order.ranges[status.changed - 1] if status.changed else None,
            held_in=held_in,
            registers=None if stop is None else _registers(registers, stop.address),
        )

    async def crash_report(self) -> CrashReportResponse | None:
        """How the game crashed, if it did: at an instruction of its own, also when it ran the
        one that a stop moved."""
        report = await self._probe.crash_report()
        if report is None:
            return None
        return replace(report, pc=self._order.stops.stands_for(report.pc))

    async def write_registers(self, registers: Registers) -> None:
        """Changes the registers of the stopped game, but for sp and pc."""
        data = _REGISTERS.pack(*registers.core, registers.doubles, registers.fpscr)
        await self._probe.write_memory(self._registers_at, data)

    def as_built(self, address: int, data: bytes) -> bytes:
        """What the game has at an address, with its own code where the jumps are."""
        shown = bytearray(data)
        for place in self._order.stops.places:
            for at, byte in enumerate(
                struct.pack("<I", place.instruction), place.address - address
            ):
                if 0 <= at < len(data):
                    shown[at] = byte
        return bytes(shown)


def _registers(data: bytes, pc: int) -> Registers:
    *core, doubles, fpscr = _REGISTERS.unpack(data)
    core[_PC] = pc
    return Registers(tuple(core), doubles, fpscr)
