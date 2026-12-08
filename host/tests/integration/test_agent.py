import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import session
from rc3ds.agent import INSTALL_CHUNK_SIZE, Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.protocol.messages import ErrorCode, InstallBeginRequest, InstallBeginResponse, Role

SIMULATOR_REFUSAL = 0xC8E083FC
TITLE_ID = 0x000400000F3D5000
AGENT_TITLE_ID = 0x000400000F3D5A00


def events(state: Path) -> list[str]:
    log = state / "events.log"
    return log.read_text().splitlines() if log.exists() else []


async def wait_for_event(state: Path, event: str) -> None:
    async with asyncio.timeout(5):
        while event not in events(state):
            await asyncio.sleep(0.01)


@pytest.fixture
async def connection(simulator_port: int) -> AsyncIterator[Connection]:
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as opened:
        yield opened


@pytest.fixture
def agent(connection: Connection) -> Agent:
    return Agent(connection, client_name="test")


async def test_hello_and_device_info(agent: Agent) -> None:
    hello = await agent.hello()
    info = await agent.device_info()

    assert hello.role is Role.AGENT
    assert (info.model, info.battery_percent, info.wifi_strength) == (1, 77, 3)
    assert info.system_version == "simulator"
    assert info.sd_free_bytes < info.sd_total_bytes


@pytest.mark.parametrize(
    "size",
    [
        1,
        INSTALL_CHUNK_SIZE - 1,
        INSTALL_CHUNK_SIZE,
        INSTALL_CHUNK_SIZE + 1,
        10 * INSTALL_CHUNK_SIZE + 7,
    ],
)
async def test_install_delivers_the_exact_bytes(
    agent: Agent, simulator_state: Path, size: int
) -> None:
    cia = os.urandom(size)
    progress: list[tuple[int, int]] = []

    report = await agent.install(
        cia, lambda received, total: progress.append((received, total)), title_id=TITLE_ID
    )

    assert (simulator_state / "installed.cia").read_bytes() == cia
    assert events(simulator_state) == [f"install {size}"]
    assert report.size == size
    assert [received for received, _ in progress] == sorted({received for received, _ in progress})
    assert progress[-1] == (size, size)


async def test_two_installs_in_a_row(agent: Agent, simulator_state: Path) -> None:
    await agent.install(b"first", title_id=TITLE_ID)
    await agent.install(b"second title", title_id=TITLE_ID)

    assert (simulator_state / "installed.cia").read_bytes() == b"second title"
    assert events(simulator_state) == ["install 5", "install 12"]


async def test_an_empty_title_is_refused_before_anything_is_sent(
    agent: Agent, simulator_state: Path
) -> None:
    with pytest.raises(ValueError, match="empty"):
        await agent.install(b"", title_id=TITLE_ID)

    assert events(simulator_state) == []


async def test_a_refused_install_reports_the_platform_result(
    agent: Agent, simulator_state: Path
) -> None:
    (simulator_state / "refuse-install").touch()

    with pytest.raises(RemoteError) as refused:
        await agent.install(b"data", title_id=TITLE_ID)

    assert refused.value.code is ErrorCode.OPERATION_FAILED
    assert refused.value.platform_result == SIMULATOR_REFUSAL
    assert not (simulator_state / "installed.cia").exists()


async def test_the_agent_recovers_after_a_refused_install(
    agent: Agent, simulator_state: Path
) -> None:
    refusal = simulator_state / "refuse-install"
    refusal.touch()
    with pytest.raises(RemoteError):
        await agent.install(b"data", title_id=TITLE_ID)
    refusal.unlink()

    await agent.install(b"data", title_id=TITLE_ID)

    assert (simulator_state / "installed.cia").read_bytes() == b"data"


async def test_installing_the_agent_itself_waits_for_its_new_build(
    simulator_port: int, simulator_state: Path
) -> None:
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as connection:
        report = await Agent(connection).install(b"new agent", title_id=AGENT_TITLE_ID)
        with pytest.raises(ConnectionLostError):
            await connection.hello("rc3ds tests")

    assert report.restarted_build == 0
    assert events(simulator_state) == ["install 9", f"launch {AGENT_TITLE_ID:016x}"]
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as fresh:
        assert (await Agent(fresh).hello()).build == 0


async def test_installing_another_title_leaves_the_agent_running(agent: Agent) -> None:
    report = await agent.install(b"game", title_id=TITLE_ID)

    assert report.restarted_build is None
    assert (await agent.hello()).role is Role.AGENT


async def test_a_dropped_connection_abandons_the_install(
    simulator_port: int, simulator_state: Path
) -> None:
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as first:
        await first.request(InstallBeginRequest(100, TITLE_ID), InstallBeginResponse)

    await wait_for_event(simulator_state, "abort")
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as second:
        await Agent(second).install(b"after the drop", title_id=TITLE_ID)

    assert events(simulator_state) == ["abort", "install 14"]
    assert not (simulator_state / "install.partial").exists()


async def test_launch_and_delete_reach_the_platform(agent: Agent, simulator_state: Path) -> None:
    await agent.launch(TITLE_ID)
    await agent.delete(TITLE_ID + 0x100)

    assert events(simulator_state) == ["launch 000400000f3d5000", "delete 000400000f3d5100"]


async def test_a_paused_launch_reaches_the_platform(agent: Agent, simulator_state: Path) -> None:
    await agent.launch(TITLE_ID, paused=True)

    assert events(simulator_state) == ["launch 000400000f3d5000 paused"]


async def test_platform_refusals_of_launch_and_delete_are_reported(agent: Agent) -> None:
    for operation in (agent.launch, agent.delete):
        with pytest.raises(RemoteError) as refused:
            await operation(0)
        assert refused.value.platform_result == SIMULATOR_REFUSAL
