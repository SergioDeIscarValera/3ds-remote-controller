"""Changing a game while it runs on a real console: a new build in the running game, its
variables, starting over, and going back in a recording, out of a crash too."""

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import burst, deploy, film, metrics, recording, session, target
from rc3ds.image import Key
from rc3ds.input import parse_steps
from rc3ds.probe import Probe
from rc3ds.protocol.messages import CrashKind
from rc3ds.reload import Reloader
from rc3ds.screenshot import Mirror
from rc3ds.variables import Variables
from tests.hardware.games import Edit, build, title_of

pytestmark = pytest.mark.hardware

CLIENT = "rc3ds hardware"
CRASH_SECONDS = 5.0
RECORDED_SECONDS = 3.0
HANG_SECONDS = 3.0
"""Longer than the probe waits for the GPU before it says that it hangs."""
FILMED_FRAMES = 30
BURST_QUIET = 1.0
BEYOND_THE_LAST_FRAME = 0xFFFFFFFF
"""Reads no frames: sending many takes time from the frame that runs."""
EVENTS_OF_A_PROGRAM = 32
"""How many the console's kernel gives to one."""

HEAVIER: Edit = ("#define GRAVITY 0.08f", "#define GRAVITY 0.4f")
CRASHES_ON_SELECT: Edit = (
    "    the_world.frames++;",
    "    the_world.frames++;\n    if (hidKeysHeld() & KEY_SELECT)\n        *(volatile int *)4 = 0;",
)
RESETS_THE_GPU_ON_SELECT: Edit = (
    "    the_world.frames++;",
    "    the_world.frames++;\n    if (hidKeysHeld() & KEY_SELECT)\n        GSPGPU_ResetGpuCore();",
)
"""It hangs at what it draws next, without the registers that the reset clears."""


@pytest.fixture(scope="module")
def first(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("first"))


@pytest.fixture(scope="module")
def heavier(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("heavier"), HEAVIER)


@pytest.fixture(scope="module")
def crashes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("crashes"), CRASHES_ON_SELECT)


@pytest.fixture(scope="module")
def hangs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("hangs"), RESETS_THE_GPU_ON_SELECT)


@pytest.fixture
async def game(console: target.Target, first: Path) -> AsyncIterator[Probe]:
    """The game at the start of its first build, installed unless it runs already."""
    async with await session.connect(console.address, console.port, CLIENT) as connection:
        done = await deploy.run_build(connection, first, client_name=CLIENT)
    port = done.port if isinstance(done, deploy.Launched) else console.port
    async with await session.connect(console.address, port, CLIENT) as connection:
        probe = Probe(connection, client_name=CLIENT)
        await probe.wait_for_main_loop()
        yield probe


async def variables_of(probe: Probe) -> Variables:
    return await Variables.of(probe, await title_of(probe))


async def frames_of(probe: Probe) -> int:
    """How many frames the game itself has counted."""
    return int(await (await variables_of(probe)).show("the_world.frames"))


async def press_select(probe: Probe) -> None:
    await probe.play_input(parse_steps(["select"]))
    async with asyncio.timeout(CRASH_SECONDS):
        while await probe.crash_report() is None:
            await asyncio.sleep(0.05)


async def test_a_new_build_goes_into_the_running_game_and_back_out(
    game: Probe, first: Path, heavier: Path
) -> None:
    reloader = await Reloader.attach(game, await title_of(game))
    before = await frames_of(game)

    for build_to_load in (heavier, first) * 5:
        done = await reloader.load(build_to_load)
        assert Key("world_step") in done.edited
        assert not done.kept

    await asyncio.sleep(0.2)
    assert await game.crash_report() is None
    assert await frames_of(game) > before


async def test_a_variable_is_set_while_the_game_runs(game: Probe) -> None:
    variables = await variables_of(game)

    await variables.set("the_world.paddle", "123")

    assert float(await variables.show("the_world.paddle")) == 123


async def test_a_screenshot_takes_nothing_from_the_heap_of_the_game(game: Probe) -> None:
    before = (await game.memory_status()).heap_used

    await game.screenshot()

    assert (await game.memory_status()).heap_used == before


async def test_a_crashed_game_goes_on_with_the_fix(game: Probe, first: Path, crashes: Path) -> None:
    reloader = await Reloader.attach(game, await title_of(game))
    await reloader.load(crashes)
    await press_select(game)
    crashed = await frames_of(game)

    done = await reloader.load(first)

    assert done.crash is not None
    await asyncio.sleep(0.5)
    assert await game.crash_report() is None
    assert await frames_of(game) > crashed


@pytest.mark.parametrize("starts_over", [False, True])
async def test_a_gpu_that_hung_draws_again(
    game: Probe, first: Path, hangs: Path, *, starts_over: bool
) -> None:
    reloader = await Reloader.attach(game, await title_of(game))
    await reloader.load(hangs)
    await press_select(game)
    report = await game.crash_report()
    assert report is not None
    assert report.kind is CrashKind.GPU_HANG

    if starts_over:
        await reloader.start_over(first)
    else:
        await reloader.load(first)

    await asyncio.sleep(HANG_SECONDS)
    assert await game.crash_report() is None
    before = await frames_of(game)
    await asyncio.sleep(0.5)
    assert await frames_of(game) > before


async def test_the_game_starts_over_out_of_a_crash(game: Probe, first: Path, crashes: Path) -> None:
    reloader = await Reloader.attach(game, await title_of(game))
    await reloader.load(crashes)
    await asyncio.sleep(1)
    await press_select(game)
    crashed = await frames_of(game)

    done = await reloader.start_over(first)

    assert done.crash is not None
    await game.wait_for_main_loop()
    assert await game.crash_report() is None
    assert await frames_of(game) < crashed


async def test_the_game_starts_over_as_often_as_one_likes(game: Probe) -> None:
    reloader = await Reloader.attach(game, await title_of(game))

    for _ in range(EVENTS_OF_A_PROGRAM + 8):
        await reloader.start_over()

    await game.wait_for_main_loop()
    assert await game.crash_report() is None


async def test_recorded_frames_come_out_the_same_again(game: Probe) -> None:
    world = await (await variables_of(game)).whereabouts("the_world")
    await recording.start(game, await title_of(game))
    seen = {}
    for _ in range(3):
        await asyncio.sleep(RECORDED_SECONDS / 3)
        held = await game.pause()
        seen[held.frame] = (await game.read_memory(*world), await game.screenshot())
        await game.resume()
    await game.pause()

    for frame in sorted(seen, reverse=True):
        assert (await recording.rewind(game, to=frame)).frame == frame
        assert (await game.read_memory(*world), await game.screenshot()) == seen[frame]
    done = await recording.replay(game)

    assert (done.crashed, done.strayed) == (False, None)
    await game.resume()


async def test_a_film_has_the_same_frames_again(game: Probe, tmp_path: Path) -> None:
    await recording.start(game, await title_of(game))
    await asyncio.sleep(FILMED_FRAMES / 60 + 0.5)
    first = (await game.pause()).frame - FILMED_FRAMES
    films = [tmp_path / "one.png", tmp_path / "other.png"]

    for path in films:
        done = await film.film(game, path, frames=FILMED_FRAMES, first=first)
        assert (done.stretch.first, len(done.stretch)) == (first, FILMED_FRAMES)

    assert films[0].read_bytes() == films[1].read_bytes()
    await game.resume()


async def test_bursts_have_every_frame_and_take_nothing_from_the_heap(game: Probe) -> None:
    before = (await game.memory_status()).heap_used

    for frames in (4, burst.DEFAULT_FRAMES):
        started = time.monotonic()
        taken = await burst.take(game, frames=frames, quiet=BURST_QUIET)
        assert time.monotonic() - started >= BURST_QUIET
        assert (len(taken.shots), taken.missing, taken.hurried) == (frames, 0, False)

    assert (await game.memory_status()).heap_used == before


async def test_a_picture_asked_for_with_a_step_is_of_the_frame_that_ran(game: Probe) -> None:
    mirror = Mirror()
    await game.pause()
    for _ in range(5):
        mirror.develop(await game.look_and_step(1, mirror))
        assert await game.screenshot(mirror) == await game.screenshot()
    await game.resume()


async def test_the_game_goes_back_out_of_a_crash(game: Probe, first: Path, crashes: Path) -> None:
    reloader = await Reloader.attach(game, await title_of(game))
    await reloader.load(crashes)
    await recording.start(game, await title_of(game))
    await asyncio.sleep(1)
    await press_select(game)
    crashed = (await game.frame_control()).frame

    held = await recording.rewind(game, frames=20)
    assert held.frame == crashed - 20
    assert (await game.read_state()).frame == held.frame
    assert await game.crash_report() is None
    again = await recording.replay(game)
    assert (again.frame, again.crashed) == (crashed, True)

    await recording.rewind(game, frames=20)
    await reloader.load(first)
    past = await recording.replay(game)
    assert not past.crashed


async def test_a_recorded_game_keeps_its_pace(game: Probe) -> None:
    await recording.start(game, await title_of(game))
    answers_the_host = (await game.read_metrics(BEYOND_THE_LAST_FRAME)).next
    await asyncio.sleep(RECORDED_SECONDS)

    read = await game.read_metrics(answers_the_host + 1)

    summary = metrics.summarize(read.start, read.frames)
    assert summary is not None
    assert summary.late == 0
