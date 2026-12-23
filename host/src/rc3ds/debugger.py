"""Stops a running game at any instruction, and takes it back to where it was before.

The game is recorded, so each of its frames comes out the same as often as it runs. Where the
game is stopped is then told by a frame and by how often it came by an instruction in it, and
the way back there is to run the frame again. Going back by one instruction, or to the last
breakpoint, is to run it again while the probe notes the last place that it came by.

Memory is watched the same way. The probe sees that it changed, and rc3ds blame finds the
instruction that did it; from then on the game stops right after it.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import time
from collections.abc import Awaitable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from rc3ds import arm, blame, recording, steps
from rc3ds.connection import RemoteError
from rc3ds.dwarf import Dwarf
from rc3ds.probe import Probe
from rc3ds.program import DebuggerError, Program
from rc3ds.protocol.messages import AddressRange, CrashReportResponse, FrameAction, RecorderMode
from rc3ds.reload import Reloader
from rc3ds.stopping import (
    MOST_LEGS,
    MOST_RANGES,
    MOST_WATCHED,
    ROOM_SIZE,
    Leg,
    Notes,
    Pass,
    Registers,
    Sight,
    Stopper,
    Watch,
)

_WAIT_MS = 30
_POLL_SECONDS = 0.02
_CRASH_LOOK_SECONDS = 0.1
_SECONDS_TO_CRASH = 5.0
_LR = 14


class _NotKeptError(Exception):
    """The recording has given up the start of the frame kept last."""


class Reason(enum.Enum):
    """Why the game stopped."""

    STOP = "it came by a place to stop at"
    CHANGE = "what it watches changed"
    INTERRUPTED = "it was asked to"
    CRASH = "it is about to crash"
    BEGINNING = "nothing before is recorded"


@dataclass(frozen=True, slots=True)
class Position:
    """A moment of the game: the end of a path that begins with a frame."""

    frame: int
    path: tuple[Leg, ...] = ()


@dataclass(frozen=True, slots=True)
class Change:
    """What the probe saw change in a frame, after the game came by a place last. None is
    known when that was before the probe was asked."""

    watched: AddressRange
    frame: int
    came_by: Pass | None = None


class Support(Protocol):
    """What a debugger has others do."""

    @property
    def notes(self) -> Notes: ...

    async def room(self) -> int:
        """The address of ROOM_SIZE bytes of the game's memory."""

    async def writers(self, frame: int, watched: AddressRange) -> Collection[int]:
        """The instructions with which a recorded frame changes some of the game's memory. The
        game must have its own code, and what is in room is lost."""


@dataclass(frozen=True, slots=True)
class _Tools:
    """The support that rc3ds gives a game that it can reload."""

    probe: Probe
    title_id: int
    known: Path | None
    notes: Notes

    async def room(self) -> int:
        reloader = await Reloader.attach(self.probe, self.title_id, known=self.known)
        return await reloader.room_for_hooks(ROOM_SIZE)

    async def writers(self, frame: int, watched: AddressRange) -> Collection[int]:
        watch = (watched.address, watched.size)
        return await blame.writers(self.probe, self.title_id, frame, watch, known=self.known)


class Debugger:
    """A recorded game that is stopped, but while a call of this runs it."""

    def __init__(self, probe: Probe, program: Program, support: Support) -> None:
        self._probe = probe
        self._support = support
        self._stopper = Stopper(probe, program, support.notes)
        self._counts_from = 0
        self._kept: int | None = None
        self._came_by: Pass | None = None
        self._writers: dict[AddressRange, set[int]] = {}
        self._interrupted = asyncio.Event()
        self.program = program
        self.breakpoints: set[int] = set()
        self.watched: list[AddressRange] = []
        self.position = Position(0)
        self.registers = Registers((0,) * 17)
        self.crash: CrashReportResponse | None = None
        self.change: Change | None = None

    @classmethod
    async def attach(
        cls, probe: Probe, title_id: int, *, known: Path | None = None
    ) -> tuple[Debugger, Reason]:
        """Stops a game, and records it if it is not recorded yet."""
        reloader = await Reloader.attach(probe, title_id, known=known)
        if reloader.run.moved():
            raise DebuggerError(
                "the game has functions that were reloaded, which a debugger cannot find; "
                "install the build and launch it to debug it"
            )
        await reloader.give_back()
        if await probe.crash_report() is None:
            if (await probe.recording_status()).mode is RecorderMode.OFF:
                await recording.start(probe, title_id, known=known)
            await probe.pause()
        program = Program(reloader.loaded, Dwarf.read(reloader.loaded.path))
        return await cls.stop(probe, program, _Tools(probe, title_id, known, reloader.leftovers))

    @classmethod
    async def stop(
        cls, probe: Probe, program: Program, support: Support
    ) -> tuple[Debugger, Reason]:
        """Takes a recorded game that is held, or crashed."""
        debugger = cls(probe, program, support)
        await debugger._stopper.settle_in(await support.room())
        if await probe.crash_report() is not None:
            return debugger, await debugger._meet_the_crash()
        frame = (await probe.frame_control()).frame
        return debugger, await debugger._settle(Reason.INTERRUPTED, frame)

    async def detach(self) -> None:
        """Lets the game run on, as if it had never been stopped."""
        if not self._is_past_saving:
            await self._stopper.take_out()
            await self._let_go()
        await self._probe.resume()

    def interrupt(self) -> None:
        """Has the game stop where its next frame starts."""
        self._interrupted.set()

    def watch(self, watched: AddressRange) -> None:
        """Has the game stop after an instruction that changes a range of its memory."""
        size = sum(each.size for each in (*self.watched, watched))
        if len(self.watched) == MOST_RANGES or size > MOST_WATCHED:
            raise DebuggerError(
                f"at most {MOST_RANGES} ranges can be watched, of {MOST_WATCHED} bytes together"
            )
        self.watched.append(watched)

    async def go_on(self, also: Collection[int] = ()) -> Reason:
        """Runs the game to the next breakpoint, or to another of the addresses, or until what
        it watches changes."""
        if self._is_past_saving:
            return Reason.CRASH
        origin, before = self.position, self.registers.pc
        places = {*self.breakpoints, *also}
        reason = await self._run(places, stops=True, watch=self._watch)
        change = self.change
        if change is None:
            return reason
        if self._is_known(change, before) or not await self._find_writers(change):
            return Reason.CHANGE
        if origin.frame == change.frame:
            await self._go_to(origin)
        else:
            await self._go_to_start(change.frame)
            await self._settle(Reason.STOP, change.frame)
        return await self.go_on(also)

    async def step(self) -> Reason:
        """Runs one instruction; a function that the game cannot stop in counts as one."""
        if self._is_past_saving:
            return Reason.CRASH
        pc = self.registers.pc
        is_a_call = arm.is_a_call(self.program.instruction_at(pc))
        back = pc + arm.WORD_SIZE if is_a_call else self.registers.core[_LR]
        following = self._first_stops([await self._next()], back)
        reason = await self._run(following, stops=True, watch=self._watch)
        if self.change is None:
            return reason
        self._writers.setdefault(self.change.watched, set()).add(pc)
        return Reason.CHANGE

    async def step_out_of(self, start: int, end: int) -> Reason:
        """Runs the game until it leaves a stretch of code, also into a function called."""
        while not self._is_past_saving:
            pc = self.registers.pc
            instruction = self.program.instruction_at(pc)
            if arm.is_a_call(instruction) or steps.goes_anywhere(instruction):
                reason = await self.step()
            else:
                ways_out = self.program.leads_out(start, end)
                reason = await self.go_on(self._first_stops(ways_out, self.registers.core[_LR]))
            pc = self.registers.pc
            if reason is not Reason.STOP or pc in self.breakpoints or not start <= pc < end:
                return reason
        return Reason.CRASH

    async def go_back(self) -> Reason:
        """Takes the game back to the last breakpoint that it came by, or to the instruction
        that last changed what it watches."""
        origin = self.position
        changed = await self._last_frame_that_changed()
        since = 0 if changed is None else changed.frame
        found = await self._look_back(self.breakpoints, down_to=since)
        if changed is not None and (found is None or found.frame <= changed.frame):
            return await self._go_back_to_the_change(changed, origin, found)
        if found is None:
            first, _ = await self.recorded()
            await self._go_to_start(first)
            return await self._settle(Reason.BEGINNING, first)
        await self._go_to(found)
        return Reason.STOP

    async def step_back(self) -> Reason:
        """Takes the game back by one instruction."""
        origin = self.position
        pc = self.registers.pc
        found = self._straight_back()
        if found is None:
            before = self.program.before(pc, self.registers.core[_LR]) - {pc}
            found = await self._look_back(before, down_to=origin.frame - 1)
        if found is not None:
            await self._go_to(found)
            await self._into_the_call(origin)
            return Reason.STOP
        if origin.path:
            await self._go_to(origin)
        if pc == self._stopper.loop and origin.frame == (await self.recorded())[0]:
            return Reason.BEGINNING
        raise DebuggerError("the game came here from where it cannot be stopped")

    async def go_to_frame(self, frame: int) -> Reason:
        """Takes the game to the start of a recorded frame, or of the nearest."""
        first, last = await self.recorded()
        wanted = min(max(frame, first), last)
        await self._go_to_start(wanted)
        return await self._settle(Reason.STOP, wanted)

    async def write_registers(self, registers: Registers) -> None:
        """Changes the registers of the stopped game, but for sp and pc."""
        await self._stopper.write_registers(registers)
        self.registers = registers

    async def read_memory(self, address: int, size: int) -> bytes:
        """The game's memory, with its own code where the debugger's jumps are."""
        return self._stopper.as_built(address, await self._probe.read_memory(address, size))

    async def write_memory(self, address: int, data: bytes) -> None:
        await self._probe.write_memory(address, data)

    async def recorded(self) -> tuple[int, int]:
        """The first frame and the last that the game can be taken to."""
        status = await self._probe.recording_status()
        return status.first, status.last

    @property
    def _is_past_saving(self) -> bool:
        """Whether the game crashed, and is not stopped before the instruction that did it."""
        return self.crash is not None and not self.position.path

    def _first_stops(self, addresses: Iterable[int], back: int) -> set[int]:
        """Where the game stops first from any of the addresses on. It comes by the start of its
        loop in the end, wherever it goes."""
        return self.program.first_stops(addresses, back) | {self._stopper.loop}

    async def _next(self) -> int:
        """Where the instruction that the game is stopped before leads."""
        pc = self.registers.pc
        target = steps.following(pc, self.program.instruction_at(pc), self.registers.core)
        if not target.is_in_memory:
            return target.address
        return int.from_bytes(await self._probe.read_memory(target.address, 4), "little")

    async def _run(
        self,
        wanted: Iterable[int],
        path: Sequence[Leg] = (),
        *,
        stops: bool = False,
        watch: Watch | None = None,
        first: Iterable[Awaitable[object]] = (),
    ) -> Reason:
        """Runs the game to the end of a path while the probe notes when it comes by the
        addresses wanted, or to the first of them if stops is set."""
        requests = self._stopper.requests(wanted, path, stops=stops, watch=watch)
        told = asyncio.gather(*first, *requests, self._let_go())
        _, seen = await asyncio.gather(told, self._stopper.look(_WAIT_MS))
        return await self._wait(seen)

    async def _let_go(self) -> None:
        self._interrupted.clear()
        self.crash = None
        self.change = None
        await self._stopper.let_go()

    async def _wait(self, seen: Sight) -> Reason:
        """Waits until the game stops, and finds out where."""
        looked = time.monotonic()
        while seen.stop is None:
            if seen.held_in is not None:
                reason = await self._settle(Reason.INTERRUPTED, seen.held_in)
                self.change = _change(seen, seen.held_in - 1)
                return reason
            if time.monotonic() - looked > _CRASH_LOOK_SECONDS:
                if await self._stopper.crash_report() is not None:
                    return await self._meet_the_crash()
                looked = time.monotonic()
            if self._interrupted.is_set():
                self._interrupted.clear()
                await self._probe.frame_control(FrameAction.PAUSE)
            seen = await self._stopper.look(_WAIT_MS)
        return await self._stopped(seen, seen.stop)

    async def _stopped(self, seen: Sight, stop: Pass) -> Reason:
        """Takes in where the game stopped."""
        if stop.frame >= self._counts_from:
            self.position = Position(stop.frame, (Leg(stop.address, stop.passes),))
        else:
            path = (*self.position.path, Leg(stop.address, 1))
            self.position = replace(self.position, path=path)
        self._counts_from = stop.frame + 1
        if seen.registers is not None:
            self.registers = seen.registers
        if len(self.position.path) == MOST_LEGS:
            await self._go_to(self.position)
        self._came_by = seen.before
        self.change = _change(seen, stop.frame)
        return Reason.STOP

    async def _settle(self, reason: Reason, frame: int) -> Reason:
        """From the start of a frame, where the game is held, to its first instruction there."""
        self._at_the_start_of(frame)
        reached = await self._run([self._stopper.loop], stops=True)
        return reason if reached is Reason.STOP else reached

    async def _go_to_start(self, frame: int) -> None:
        """Holds the game where a recorded frame starts."""
        await self._stopper.disarm()
        await self._probe.go_to_frame(frame)
        self._at_the_start_of(frame)

    def _at_the_start_of(self, frame: int) -> None:
        self._stopper.leaves()
        self._counts_from = frame

    async def _keep(self, frame: int) -> None:
        """Has the probe keep the start of a frame, to come back there at once."""
        self._kept = None
        await self._stopper.disarm()
        if await self._probe.go_to_frame(frame) != frame:
            await self._probe.keep_moment()
        self._kept = frame

    async def _return(self, frame: int) -> None:
        """Holds the game where a frame that is kept starts."""
        if await self._probe.send_to_frame(frame) != frame:
            raise _NotKeptError

    async def _go_to(
        self, position: Position, notes: Iterable[int] = (), *, watch: Watch | None = None
    ) -> Position | None:
        """Takes the game to a position, and tells the last of the addresses noted that it came
        by on the way."""
        noted, frame = tuple(notes), position.frame
        if frame != self._kept:
            await self._keep(frame)
        self._at_the_start_of(frame)
        try:
            reason = await self._run(noted, position.path, watch=watch, first=[self._return(frame)])
        except _NotKeptError:
            self._kept = None
            return await self._go_to(position, noted, watch=watch)
        if reason is not Reason.STOP or self.registers.pc != position.path[-1].address:
            raise DebuggerError("the game did not come the same way again")
        return _position(self._came_by)

    async def _look_back(self, addresses: Iterable[int], *, down_to: int) -> Position | None:
        """The last time that the game came by any of the addresses before it came here. It
        looks at older frames up to one, or to the last moment kept before that."""
        wanted = [at for at in addresses if self.program.can_stop_at(at)]
        if not wanted:
            return None
        frame = self.position.frame
        if self.position.path:
            found = await self._go_to(self.position, wanted)
        else:
            found = _position((await self._replay_the_crash(wanted)).before)
        first, _ = await self.recorded()
        while found is None and frame > max(first, down_to):
            found, frame = await self._last_before(frame, wanted)
        return found

    async def _last_before(self, frame: int, wanted: Sequence[int]) -> tuple[Position | None, int]:
        """The last time that the game came by any of the addresses between the last moment
        kept before a frame and that frame; and that moment."""
        await self._stopper.disarm()
        moment = await self._probe.send_to_frame(frame - 1)
        if moment < frame - 1:
            await self._probe.send_to_frame(moment)
        self._at_the_start_of(moment)
        requests = self._stopper.requests(wanted)
        await asyncio.gather(*requests, self._probe.step(frame - moment))
        return _position((await self._stopper.look()).before), moment

    def _straight_back(self) -> Position | None:
        """Where the game was an instruction ago, if it can only have been there."""
        if not self.position.path:
            return None
        *earlier, here = self.position.path
        there = here.address - arm.WORD_SIZE
        if not self.program.can_stop_at(there):
            return None
        if not self.program.is_only_before(here.address, there):
            return None
        passes = here.passes - (bool(earlier) and earlier[-1].address == there)
        path = (*earlier, Leg(there, passes)) if passes else tuple(earlier)
        return replace(self.position, path=path)

    async def _into_the_call(self, origin: Position) -> None:
        """From a call through a register to the end of what it called, on the way back from
        origin."""
        call = self.program.instruction_at(self.registers.pc)
        if not origin.path or not arm.is_a_call(call) or arm.is_a_branch(call):
            return
        found = self.position
        ends = self.program.ends_of(await self._next())
        last = await self._go_to(origin, [self.registers.pc, *ends])
        await self._go_to(last or found)

    @property
    def _watch(self) -> Watch | None:
        """What is watched, and the places right after the instructions known to change it."""
        if not self.watched:
            return None
        writers = {at for each in self.watched for at in self._writers.get(each, ())}
        after = {place for at in writers for place in self.program.right_after(at)}
        return Watch(self.watched, writers | after)

    def _is_known(self, change: Change, before: int | None = None) -> bool:
        """Whether the last instruction that the game came by, or else the one at before, is
        one known to make the change."""
        writer = before if change.came_by is None else change.came_by.address
        return writer in self._writers.get(change.watched, ())

    async def _find_writers(self, change: Change) -> bool:
        """Looks for what made a change; false if that is nothing new."""
        await self._go_to_start(change.frame)
        await self._stopper.take_out()
        sites = await self._support.writers(change.frame, change.watched)
        await self._stopper.settle_in(await self._support.room())
        self._kept = None
        found = {place for site in sites for place in self.program.stops_before(site)}
        known = self._writers.setdefault(change.watched, set())
        is_new = not found <= known
        known |= found
        return is_new

    async def _last_frame_that_changed(self) -> Change | None:
        """The last frame that left what is watched other than it found it, or that did so
        before the game came here."""
        if not self.watched:
            return None
        frame = self.position.frame
        now = await self._read_watched()
        await self._go_to_start(frame)
        for watched, before, after in zip(
            self.watched, await self._read_watched(), now, strict=True
        ):
            if before != after:
                return Change(watched, frame)
        since, _ = await self.recorded()
        found = None
        for watched in self.watched:
            changed = await self._last_to_change(watched, frame, since)
            if changed is not None:
                found, since = Change(watched, changed), changed + 1
        return found

    async def _last_to_change(self, watched: AddressRange, frame: int, since: int) -> int | None:
        """The last frame before one that changed a range, but for those before another."""
        while frame > since:
            moment = await self._probe.go_to_frame(frame, watch=(watched.address, watched.size))
            changed = (await self._probe.recording_status()).changed
            if changed != recording.NOWHERE:
                return changed if changed >= since else None
            frame = moment
        return None

    async def _read_watched(self) -> list[bytes]:
        return await asyncio.gather(
            *(self._probe.read_memory(each.address, each.size) for each in self.watched)
        )

    async def _go_back_to_the_change(
        self, changed: Change, origin: Position, breakpoint: Position | None
    ) -> Reason:
        """From origin back to the last change, or to a breakpoint that the game came by after
        it."""
        change = await self._last_change(changed, origin)
        if not self._is_known(change) and await self._find_writers(change):
            change = await self._last_change(changed, origin)
        if (
            breakpoint is not None
            and breakpoint.frame == changed.frame
            and await self._last_change(changed, breakpoint) == change
        ):
            await self._go_to(breakpoint)
            return Reason.STOP
        came_from = _position(change.came_by)
        if came_from is not None and self._is_known(change):
            await self._go_to(came_from)
        else:
            await self._go_to_start(change.frame)
            await self._settle(Reason.STOP, change.frame)
        self.change = change
        return Reason.CHANGE

    async def _last_change(self, changed: Change, until: Position) -> Change:
        """The last change that a frame made, or made until the game came to a position."""
        frame = changed.frame
        if until.frame != frame:
            await self._go_to_start(frame)
            requests = self._stopper.requests((), watch=self._watch)
            await asyncio.gather(*requests, self._probe.step(1))
            return _change(await self._stopper.look(), frame) or changed
        if until.path:
            await self._go_to(until, watch=self._watch)
            return self.change or changed
        return _change(await self._replay_the_crash((), watch=self._watch), frame) or changed

    async def _meet_the_crash(self) -> Reason:
        """Takes a game that crashed back to the instruction that did it, where it can wait."""
        report = await self._stopper.crash_report()
        if report is None:
            raise DebuggerError("the game has not crashed")
        self.position = Position((await self._probe.frame_control()).frame)
        with contextlib.suppress(RemoteError):
            if not self.program.can_stop_at(report.pc):
                report = await self._crash_without_stops()
            if self.program.can_stop_at(report.pc):
                found = _position((await self._replay_the_crash([report.pc])).before)
                if found is not None:
                    await self._go_to(found)
        if not self.position.path:
            self.registers = _registers_of(report)
        self.crash = report
        return Reason.CRASH

    async def _crash_without_stops(self) -> CrashReportResponse:
        """How the game crashes in its own code, if it did so in what a debugger left there."""
        await self._replay_the_crash(())
        assert self.crash is not None
        return self.crash

    async def _replay_the_crash(self, noted: Sequence[int], watch: Watch | None = None) -> Sight:
        """Runs the frame that crashed again, up to where the game crashes."""
        await self._go_to_start(self.position.frame)
        await asyncio.gather(*self._stopper.requests(noted, watch=watch), self._let_go())
        deadline = time.monotonic() + _SECONDS_TO_CRASH
        while (report := await self._stopper.crash_report()) is None:
            if time.monotonic() > deadline:
                raise DebuggerError("the game did not crash the same way again")
            await asyncio.sleep(_POLL_SECONDS)
        self.crash = report
        return await self._stopper.look()


def _registers_of(report: CrashReportResponse) -> Registers:
    core = [getattr(report, f"r{index}") for index in range(13)]
    return Registers((*core, report.sp, report.lr, report.pc, report.cpsr))


def _position(came_by: Pass | None) -> Position | None:
    """Where a pass is that was counted from the start of its frame."""
    if came_by is None:
        return None
    return Position(came_by.frame, (Leg(came_by.address, came_by.passes),))


def _change(seen: Sight, frame: int) -> Change | None:
    return None if seen.changed is None else Change(seen.changed, frame, seen.before)
