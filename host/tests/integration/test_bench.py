import asyncio
import shutil
from pathlib import Path

import pytest

from rc3ds import session
from rc3ds.bench import TRANSFER_PATH, Result, measure_agent, measure_changes
from rc3ds.probe import Probe
from tests.machine import RELOAD_GAMES

GAME = 0x000400000F3D5B00
BUILD = RELOAD_GAMES / "first.elf"


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with the game in its memory."""
    state = tmp_path_factory.mktemp("simulator")
    shutil.copy(BUILD, state / "game.elf")
    return state


async def test_a_run_against_the_agent_measures_every_step_and_cleans_up(
    simulator_port: int, simulator_state: Path
) -> None:
    (simulator_state / "sd" / "3ds" / "rc3ds").mkdir(parents=True, exist_ok=True)
    result = Result("test", 0, 1)

    await measure_agent(result, "127.0.0.1", simulator_port)

    assert sorted(result.samples) == [
        "connect",
        "device_info",
        "discover",
        "pull",
        "push",
        "request",
    ]
    assert all(len(values) == 1 and values[0] > 0 for values in result.samples.values())
    assert not (simulator_state / "sd" / TRANSFER_PATH.lstrip("/")).exists()


async def test_changing_a_game_is_measured_and_leaves_it_running(probe_port: int) -> None:
    result = Result("test", 0, 1)

    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await measure_changes(result, probe, GAME, BUILD, RELOAD_GAMES / "second.elf")
        frame = (await probe.frame_control()).frame
        await asyncio.sleep(0.2)
        later = (await probe.frame_control()).frame

    assert {name: len(values) for name, values in result.samples.items()} == {
        "reload": 2,
        "start_over": 1,
        "record": 1,
        "recorded_frame": 1,
        "recorded_cpu": 1,
        "rewind": 1,
    }
    assert later > frame
