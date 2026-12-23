"""The debugger, on a game that an emulated processor runs."""

import asyncio
import struct
from collections.abc import Iterator, Mapping
from dataclasses import replace
from itertools import pairwise
from typing import cast

import pytest

from rc3ds.connection import RemoteError
from rc3ds.debugger import Debugger, Reason
from rc3ds.dwarf import Dwarf
from rc3ds.image import Image
from rc3ds.probe import Probe
from rc3ds.program import DebuggerError, Program
from rc3ds.protocol.messages import AddressRange
from rc3ds.stopping import ROOM_SIZE
from tests.recorded_game import GAME, ROOM, RecordedGame, State

A_FEW_FRAMES = 7
MANY_FRAMES = 30
CRASHES_IN = 9

IMAGE = Image.read(GAME)
PROGRAM = Program(IMAGE, Dwarf.read(GAME))

Moment = tuple[int, State]


class Noted:
    def __init__(self) -> None:
        self.instructions: dict[int, int] = {}

    def note(self, instructions: Mapping[int, int]) -> None:
        self.instructions |= instructions

    def forget(self) -> None:
        self.instructions.clear()

    def give_back_to(self, game: RecordedGame) -> None:
        for at, instruction in self.instructions.items():
            game.write(at, struct.pack("<I", instruction))
        self.forget()


class Helper:
    """Finds who writes by running the game apart, one instruction after another."""

    def __init__(self, game: RecordedGame) -> None:
        self._game = game
        self.searches = 0
        self.notes = Noted()

    async def room(self) -> int:
        return ROOM

    async def writers(self, frame: int, watched: AddressRange) -> set[int]:
        assert self._game.read(IMAGE.code.address, len(IMAGE.code.data)) == IMAGE.code.data
        self._game.write(ROOM, bytes(ROOM_SIZE))
        self.searches += 1
        return {pc for number, pc, *_ in changes(frame + 1, watched) if number == frame}


async def stop(game: RecordedGame, helper: Helper | None = None) -> Debugger:
    support = helper or Helper(game)
    debugger, reason = await Debugger.stop(cast(Probe, game), PROGRAM, support)
    assert reason is Reason.INTERRUPTED
    return debugger


def now(debugger: Debugger) -> Moment:
    registers = debugger.registers
    return debugger.position.frame, State(registers.core, registers.doubles, registers.fpscr)


def truth(frames: int, game: RecordedGame | None = None) -> list[Moment]:
    """What the game goes through when nothing stops it, where it may be stopped."""
    trace = (game or RecordedGame(IMAGE)).trace(frames)
    return [(frame, state) for frame, state in trace if PROGRAM.can_stop_at(state.pc)]


def steps_with_what_they_leave(
    frames: int, watched: AddressRange
) -> Iterator[tuple[int, int, bytes, bytes]]:
    """The frame and the address of each instruction, and what is in some memory before and
    after it."""
    game = RecordedGame(IMAGE)
    states = ((*now, game.read(watched.address, watched.size)) for now in game.trace(frames))
    for (frame, state, before), (_, _, after) in pairwise(states):
        yield frame, state.pc, before, after


def changes(frames: int, watched: AddressRange) -> list[tuple[int, int, bytes, bytes]]:
    """The instructions that change some of the game's memory."""
    steps = steps_with_what_they_leave(frames, watched)
    return [step for step in steps if step[2] != step[3]]


def variable(name: str) -> AddressRange:
    return AddressRange(address(name), 4)


def address(name: str) -> int:
    return next(item.address for item in IMAGE.items if str(item.key) == name)


async def test_steps_through_each_instruction_and_back_with_every_register_as_it_was() -> None:
    expected = truth(A_FEW_FRAMES)

    debugger = await stop(RecordedGame(IMAGE))
    for index, moment in enumerate(expected):
        assert now(debugger) == moment, index
        assert await debugger.step() is Reason.STOP
    for index, moment in reversed(list(enumerate(expected))):
        assert await debugger.step_back() is Reason.STOP
        assert now(debugger) == moment, index
    assert await debugger.step_back() is Reason.BEGINNING
    assert now(debugger) == expected[0]


async def test_goes_from_breakpoint_to_breakpoint_and_back() -> None:
    places = {address("depth"), address("add"), address("use")}
    expected = [moment for moment in truth(MANY_FRAMES) if moment[1].pc in places]

    debugger = await stop(RecordedGame(IMAGE))
    debugger.breakpoints = places
    for index, moment in enumerate(expected):
        assert await debugger.go_on() is Reason.STOP
        assert now(debugger) == moment, index
    for index, moment in reversed(list(enumerate(expected[:-1]))):
        assert await debugger.go_back() is Reason.STOP
        assert now(debugger) == moment, index
    assert await debugger.go_back() is Reason.BEGINNING
    assert debugger.position.frame == 0


async def test_notes_every_instruction_that_the_game_lacks_until_it_has_them_back() -> None:
    game = RecordedGame(IMAGE)
    helper = Helper(game)
    debugger = await stop(game, helper)
    for name in ("depth", "add", "use"):
        debugger.breakpoints = {address(name)}
        assert await debugger.go_on() is Reason.STOP
        lacks = lacking(game)
        assert lacks
        assert lacks.items() <= helper.notes.instructions.items()

    await debugger.detach()

    assert not lacking(game)
    assert not helper.notes.instructions


def lacking(game: RecordedGame) -> dict[int, int]:
    """The instructions of the build that the game has others in place of."""
    code = IMAGE.code
    running = struct.iter_unpack("<I", game.read(code.address, len(code.data)))
    pairs = zip(struct.iter_unpack("<I", code.data), running, strict=True)
    return {
        code.address + index * 4: own for index, ((own,), (now,)) in enumerate(pairs) if own != now
    }


async def test_goes_back_over_frames_of_which_no_start_was_kept() -> None:
    begins = address("choose")
    expected = [moment for moment in truth(MANY_FRAMES) if moment[1].pc == begins]

    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    await debugger.go_to_frame(0)
    debugger.breakpoints = {begins}
    for _ in expected:
        await debugger.go_on()
    assert now(debugger) == expected[-1]
    game.drop_moments()
    debugger.breakpoints = {address("frame")}
    await debugger.go_back()
    debugger.breakpoints = {begins}
    assert await debugger.go_back() is Reason.STOP
    assert now(debugger) == expected[-2]


@pytest.mark.parametrize("name", ["frame", "choose", "main", "use"])
async def test_runs_until_it_leaves_a_stretch_of_code(name: str) -> None:
    code = PROGRAM.function_at(address(name))
    assert code is not None
    trace = truth(A_FEW_FRAMES)
    stretch = range(code.address, code.address + len(code.data))

    debugger = await stop(RecordedGame(IMAGE))
    debugger.breakpoints = {code.address}
    await debugger.go_on([] if name != "main" else [address("frame")])
    if name == "main":
        await debugger.go_back()
    entered = trace.index(now(debugger))
    expected = next(moment for moment in trace[entered:] if moment[1].pc not in stretch)
    debugger.breakpoints = set()
    assert await debugger.step_out_of(stretch.start, stretch.stop) is Reason.STOP
    assert now(debugger) == expected


async def test_stops_before_the_instruction_that_crashes_and_goes_back_from_there() -> None:
    expected = truth(CRASHES_IN - 1, RecordedGame(IMAGE, CRASHES_IN))

    debugger = await stop(RecordedGame(IMAGE, CRASHES_IN))
    assert await debugger.go_on() is Reason.CRASH
    assert debugger.crash is not None
    assert debugger.crash.message == "abort() called"
    assert debugger.registers.pc == debugger.crash.pc
    assert debugger.position.frame == CRASHES_IN - 1
    assert await debugger.step_back() is Reason.STOP
    assert debugger.crash is None
    debugger.breakpoints = {address("choose")}
    assert await debugger.go_back() is Reason.STOP
    assert await debugger.go_back() is Reason.STOP
    assert now(debugger) == [each for each in expected if each[1].pc == address("choose")][-1]
    debugger.breakpoints = set()
    assert await debugger.go_on() is Reason.CRASH


async def test_shows_each_time_the_same_instruction_that_cannot_read_what_it_is_to() -> None:
    game = RecordedGame(IMAGE, lost_at=CRASHES_IN)
    debugger = await stop(game)
    for _ in range(3):
        assert await debugger.go_on() is Reason.CRASH
        assert debugger.registers.pc == address("add")
        assert debugger.registers.core[0] == 0
        assert debugger.position.frame == CRASHES_IN - 1
    assert await debugger.step() is Reason.CRASH
    assert await debugger.step_back() is Reason.STOP
    assert await debugger.step() is Reason.STOP
    assert debugger.registers.pc == address("add")
    assert await debugger.step() is Reason.CRASH
    assert debugger.registers.pc == address("add")


async def test_finds_where_a_game_crashed_in_what_a_debugger_left_in_it() -> None:
    game = RecordedGame(IMAGE, lost_at=CRASHES_IN)
    helper = Helper(game)
    await (await stop(game, helper)).go_on()
    await game.host_left()
    helper.notes.give_back_to(game)
    report = await game.crash_report()
    assert report is not None
    assert not PROGRAM.can_stop_at(report.pc)
    debugger, reason = await Debugger.stop(cast(Probe, game), PROGRAM, Helper(game))
    assert reason is Reason.CRASH
    assert debugger.registers.pc == address("add")


async def test_shows_a_crash_that_was_not_recorded() -> None:
    game = RecordedGame(IMAGE, crash_at=1)
    await game.resume()
    await game.frame_control()
    game.forget()
    debugger, reason = await Debugger.stop(cast(Probe, game), PROGRAM, Helper(game))
    assert reason is Reason.CRASH
    assert debugger.registers.core[14] - 4 == debugger.registers.pc
    assert await debugger.go_on() is Reason.CRASH
    assert await debugger.step() is Reason.CRASH
    with pytest.raises((DebuggerError, RemoteError)):
        await debugger.step_back()


async def test_stops_where_the_next_frame_starts_when_it_is_asked_to() -> None:
    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    running = asyncio.create_task(debugger.go_on())
    for _ in range(10):
        await asyncio.sleep(0)
    debugger.interrupt()
    assert await running is Reason.INTERRUPTED
    assert debugger.registers.pc == game.loop_starts
    assert debugger.position.frame > 0


async def test_leaves_the_game_as_it_would_be_without_it() -> None:
    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    debugger.breakpoints = {address("add")}
    for _ in range(5):
        await debugger.go_on()
    await debugger.detach()
    assert game.read(IMAGE.code.address, len(IMAGE.code.data)) == IMAGE.code.data
    last = (await game.pause()).frame
    assert game.state.core[4:12] == list(RecordedGame(IMAGE).trace(last))[-1][1].core[4:12]
    assert game.word("frames") == last


async def test_takes_a_game_that_got_back_what_a_debugger_that_vanished_noted() -> None:
    game = RecordedGame(IMAGE)
    helper = Helper(game)
    first = await stop(game, helper)
    first.breakpoints = {address("add"), address("depth")}
    await first.go_on()
    await game.host_left()
    await game.frame_control()
    await game.pause()
    assert lacking(game)
    helper.notes.give_back_to(game)
    assert not lacking(game)
    second = await stop(game)
    assert await second.step() is Reason.STOP
    await second.detach()
    assert not lacking(game)


async def test_shows_the_code_as_it_was_built_and_changes_registers() -> None:
    begins = address("add")

    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    debugger.breakpoints = {begins}
    await debugger.go_on()
    assert game.read(begins, 4) != IMAGE.read_bytes(begins, 4)
    assert await debugger.read_memory(begins - 2, 8) == IMAGE.read_bytes(begins - 2, 8)
    where = debugger.registers.core[0]
    before = game.word_at(where)
    core = (debugger.registers.core[0], 1000, *debugger.registers.core[2:])
    await debugger.write_registers(replace(debugger.registers, core=core))
    for _ in range(3):
        await debugger.step()
    assert game.word_at(where) == before + 1000


@pytest.mark.parametrize("name", ["total", "chosen", "uses", "height"])
async def test_stops_right_after_each_change_of_what_it_watches(name: str) -> None:
    watched = variable(name)
    expected = changes(A_FEW_FRAMES, watched)
    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    debugger.watch(watched)
    for frame, writer, _, left in expected:
        assert await debugger.go_on() is Reason.CHANGE
        assert debugger.position.frame == frame
        assert game.read(watched.address, 4) == left
        assert debugger.registers.pc in PROGRAM.first_stops([writer + 4], 0)


@pytest.mark.parametrize("name", ["total", "chosen", "uses", "height"])
async def test_goes_back_to_the_instruction_that_made_each_change(name: str) -> None:
    watched = variable(name)
    expected = [each for each in changes(A_FEW_FRAMES, watched) if each[0] < A_FEW_FRAMES - 1]
    game = RecordedGame(IMAGE)
    debugger = await stop(game)
    debugger.breakpoints = {address("frame")}
    for _ in range(A_FEW_FRAMES):
        await debugger.go_on()
    debugger.breakpoints = set()
    debugger.watch(watched)
    for frame, writer, found, _ in reversed(expected):
        assert await debugger.go_back() is Reason.CHANGE
        assert (debugger.position.frame, debugger.registers.pc) in {
            (frame, place) for place in PROGRAM.stops_before(writer)
        }
        assert game.read(watched.address, 4) == found
    assert await debugger.go_back() is Reason.BEGINNING


async def test_searches_for_a_writer_only_once() -> None:
    game = RecordedGame(IMAGE)
    helper = Helper(game)
    debugger = await stop(game, helper)
    debugger.watch(variable("frames"))
    for _ in range(20):
        assert await debugger.go_on() is Reason.CHANGE
    for _ in range(20):
        assert await debugger.go_back() is Reason.CHANGE
    assert helper.searches == 1


async def test_breakpoints_and_changes_come_in_their_order() -> None:
    watched, place = variable("chosen"), address("choose")
    expected = [
        (frame, pc)
        for frame, pc, before, after in steps_with_what_they_leave(MANY_FRAMES, watched)
        if pc == place or before != after
    ]
    debugger = await stop(RecordedGame(IMAGE))
    debugger.breakpoints = {address("frame")}
    for _ in range(MANY_FRAMES):
        await debugger.go_on()
    debugger.breakpoints = {place}
    debugger.watch(watched)
    for moment in reversed([each for each in expected if each[0] < MANY_FRAMES - 1]):
        reason = await debugger.go_back()
        assert (debugger.position.frame, debugger.registers.pc) == moment
        assert reason is (Reason.STOP if moment[1] == place else Reason.CHANGE)


async def test_a_step_that_changes_what_is_watched_says_so() -> None:
    watched = variable("frames")
    writer = changes(1, watched)[0][1]
    debugger = await stop(RecordedGame(IMAGE))
    debugger.breakpoints = {writer}
    debugger.watch(watched)
    assert await debugger.go_on() is Reason.STOP
    assert await debugger.step() is Reason.CHANGE
    assert debugger.registers.pc == writer + 4
    assert await debugger.step() is Reason.STOP


async def test_watches_no_more_than_the_probe_can() -> None:
    debugger = await stop(RecordedGame(IMAGE))
    debugger.watch(AddressRange(address("total"), 200))
    with pytest.raises(DebuggerError, match="256 bytes"):
        debugger.watch(AddressRange(address("total"), 57))
