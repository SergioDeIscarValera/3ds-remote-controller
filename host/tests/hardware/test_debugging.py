"""Debugging a game on a real console, which goes back from a null pointer to its cause."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import blame, deploy, profiler, recording, session, target
from rc3ds.debugger import Debugger, Reason
from rc3ds.probe import Probe
from rc3ds.protocol.messages import AddressRange, CrashKind
from rc3ds.variables import Variables
from tests.hardware.games import Edit, back_to_the_agent, build, title_of

pytestmark = pytest.mark.hardware

CLIENT = "rc3ds hardware"
CRASH_SECONDS = 10.0
STEPS = 40
LOSES_A_POINTER: Edit = (
    "    the_world.frames++;",
    "    static u32 *counter = &the_world.frames;\n"
    "    (*counter)++;\n"
    "    if (the_world.frames == 240)\n"
    "        counter = NULL;",
)
POINTER = "world_step::counter"


@pytest.fixture(scope="module")
def loses_a_pointer(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("loses"), LOSES_A_POINTER)


@pytest.fixture
async def game(console: target.Target, loses_a_pointer: Path) -> AsyncIterator[Probe]:
    """The game just launched, as one that was reloaded cannot be debugged, and recorded."""
    await back_to_the_agent(console)
    async with await session.connect(console.address, console.port, CLIENT) as connection:
        done = await deploy.run_build(connection, loses_a_pointer, client_name=CLIENT)
    assert isinstance(done, deploy.Launched)
    async with await session.connect(console.address, done.port, CLIENT) as connection:
        probe = Probe(connection, client_name=CLIENT)
        await probe.wait_for_main_loop()
        await recording.start(probe, await title_of(probe))
        yield probe


async def crash_of(game: Probe) -> CrashKind:
    async with asyncio.timeout(CRASH_SECONDS):
        while (report := await game.crash_report()) is None:
            await asyncio.sleep(0.05)
    return report.kind


async def test_goes_back_from_a_null_pointer_to_where_it_was_set(game: Probe) -> None:
    title = await title_of(game)
    pointer = await (await Variables.of(game, title)).whereabouts(POINTER)
    assert await crash_of(game) is CrashKind.DATA_ABORT

    debugger, reason = await Debugger.attach(game, title)

    assert reason is Reason.CRASH
    crashed = debugger.position.frame
    assert await debugger.read_memory(*pointer) == bytes(4)
    debugger.watch(AddressRange(*pointer))
    assert await debugger.go_back() is Reason.CHANGE
    assert debugger.position.frame == crashed - 1
    assert await debugger.read_memory(*pointer) != bytes(4)
    assert await debugger.go_on() is Reason.CHANGE
    assert await debugger.read_memory(*pointer) == bytes(4)
    assert await debugger.go_on() is Reason.CRASH
    assert debugger.position.frame == crashed


async def test_steps_back_through_the_registers_that_it_came_by(game: Probe) -> None:
    debugger, _ = await Debugger.attach(game, await title_of(game))
    seen = []
    for _ in range(STEPS):
        seen.append((debugger.position.frame, debugger.registers))
        assert await debugger.step() is Reason.STOP

    for moment in reversed(seen):
        assert await debugger.step_back() is Reason.STOP
        assert (debugger.position.frame, debugger.registers) == moment

    await debugger.detach()
    frame = (await game.frame_control()).frame
    await asyncio.sleep(0.2)
    assert (await game.frame_control()).frame > frame


async def test_tells_who_changed_a_variable_and_what_takes_the_time(game: Probe) -> None:
    title = await title_of(game)
    await asyncio.sleep(1)

    told = blame.describe(await blame.blame(game, title, "the_world.frames"))
    done = await profiler.profile(game, title, frames=1, at=await profiler.slowest_frame(game))

    assert "in world_step" in told
    assert "called by main loop" in told
    assert any(key is not None and key.name == "draw_frame" for key in done.keys)
    assert await game.crash_report() is None
