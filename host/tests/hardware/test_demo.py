"""The whole loop on a real console with the probe demo: install, launch, input, stepping,
state, logs, screenshots, metrics, a crash and the return to the agent."""

import asyncio
import io

import pytest

from rc3ds import cli, discovery, scenario, session, soak, target
from rc3ds.agent import Agent
from rc3ds.input import parse_steps
from rc3ds.probe import Probe
from rc3ds.protocol.messages import CrashKind, Role
from rc3ds.runner import Runner, describe
from tests.hardware.conftest import DEMO_CIA, DEMO_SCENARIOS

pytestmark = pytest.mark.hardware

DEMO = 0x000400000F3D5B00
AGENT = 0x000400000F3D5A00


async def back_to_the_agent(console: target.Target) -> None:
    """Stops a game left running, so each test starts from the agent."""
    async with await session.connect(console.address, console.port, "rc3ds hardware") as connection:
        if (await connection.hello("rc3ds hardware")).role is Role.AGENT:
            return
        await Probe(connection).stop()
    assert await discovery.wait_for(console.address, Role.AGENT) is not None


@pytest.fixture(scope="module")
def installed(console: target.Target) -> target.Target:
    assert cli.main(["--host", console.address, "install", str(DEMO_CIA)]) == 0
    return console


async def test_the_agent_answers_with_its_title(console: target.Target) -> None:
    await back_to_the_agent(console)
    async with await session.connect(console.address, console.port, "rc3ds hardware") as connection:
        hello = await Agent(connection).hello()

    assert (hello.role, hello.title_id) == (Role.AGENT, AGENT)


async def test_the_demo_scenarios_pass(
    installed: target.Target, tmp_path_factory: pytest.TempPathFactory
) -> None:
    await back_to_the_agent(installed)
    runner = Runner(installed.address, installed.port, tmp_path_factory.mktemp("results"))

    results = [await runner.run(each) for each in scenario.load_all([DEMO_SCENARIOS])]

    failed = [describe(result) for result in results if not result.passed]
    assert not failed, "\n".join(failed)
    assert len(results) == 3


async def test_a_crash_is_reported_and_the_console_returns_to_the_agent(
    installed: target.Target,
) -> None:
    await back_to_the_agent(installed)
    async with await session.connect(
        installed.address, installed.port, "rc3ds hardware"
    ) as connection:
        await Agent(connection).launch(DEMO)
    game = await discovery.wait_for(installed.address, Role.PROBE, title_id=DEMO)
    assert game is not None

    async with await session.connect(game.address, game.port, "rc3ds hardware") as connection:
        probe = Probe(connection)
        await probe.wait_for_main_loop()
        await probe.play_input(parse_steps(["select"]))
        report = None
        for _ in range(100):
            report = await probe.crash_report()
            if report is not None:
                break
            await asyncio.sleep(0.05)
        assert report is not None
        assert report.kind is CrashKind.DATA_ABORT
        assert report.fault_address == 0
        await probe.stop()

    agent = await discovery.wait_for(installed.address, Role.AGENT)
    assert agent is not None
    assert agent.title_id == AGENT


async def test_two_soak_cycles_pass(installed: target.Target) -> None:
    await back_to_the_agent(installed)

    done = await soak.soak(installed, DEMO_CIA.read_bytes(), float("inf"), 2, io.StringIO())

    assert [(cycle.ending, cycle.failure) for cycle in done] == [("crash", None), ("stop", None)]
