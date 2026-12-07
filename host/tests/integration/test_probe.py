import subprocess
from pathlib import Path

import pytest

from rc3ds import cli, discovery
from rc3ds.connection import Connection
from rc3ds.discovery import Console
from rc3ds.probe import Probe
from rc3ds.protocol.messages import Role

GAME = 0x000400000F3D5B00
AGENT = 0x000400000F3D5A00


def run(port: int, *arguments: str) -> int:
    return cli.main(["--host", f"127.0.0.1:{port}", *arguments])


def pretend_the_console_comes_back_as(
    monkeypatch: pytest.MonkeyPatch, console: Console | None
) -> list[tuple[str, Role, int | None]]:
    waited: list[tuple[str, Role, int | None]] = []

    async def fake_wait_for(
        address: str, role: Role, *, title_id: int | None = None, **options: object
    ) -> Console | None:
        waited.append((address, role, title_id))
        return console

    monkeypatch.setattr(discovery, "wait_for", fake_wait_for)
    return waited


async def test_the_probe_says_it_is_a_probe(probe_port: int) -> None:
    async with await Connection.open("127.0.0.1", probe_port) as connection:
        hello = await Probe(connection).hello()

    assert hello.role is Role.PROBE
    assert hello.title_id == GAME


def test_info_names_the_probe_and_asks_nothing_else(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "info") == 0

    assert capsys.readouterr().out.splitlines() == [f"probe    build 0, title {GAME:016X}"]


def test_stop_ends_the_game_without_waiting(
    probe_port: int,
    probe_process: subprocess.Popen[str],
    simulator_state: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run(probe_port, "stop", "--no-wait") == 0

    assert probe_process.wait(timeout=5) == 0
    assert (simulator_state / "events.log").read_text() == "stop\n"
    assert capsys.readouterr().out == f"stopped {GAME:016X}\n"


def test_stop_waits_for_the_agent_to_answer_again(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agent = Console("127.0.0.1", 33300, Role.AGENT, 138, AGENT, "Sergio")
    waited = pretend_the_console_comes_back_as(monkeypatch, agent)

    assert run(probe_port, "stop") == 0

    assert waited == [("127.0.0.1", Role.AGENT, None)]
    assert "agent build 138 answered after" in capsys.readouterr().out


def test_stop_fails_when_the_agent_does_not_come_back(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pretend_the_console_comes_back_as(monkeypatch, None)

    assert run(probe_port, "stop") == 1

    assert "no agent answered at 127.0.0.1" in capsys.readouterr().err


def test_stop_refuses_the_agent_itself(
    simulator_port: int, simulator_state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(simulator_port, "stop") == 1

    assert "not a game that links the probe" in capsys.readouterr().err
    assert not (simulator_state / "events.log").exists()


def test_launch_can_wait_for_the_games_probe(
    simulator_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    probe = Console("127.0.0.1", 33300, Role.PROBE, 3, GAME, "Sergio")
    waited = pretend_the_console_comes_back_as(monkeypatch, probe)

    assert run(simulator_port, "launch", f"{GAME:016X}", "--wait") == 0

    assert waited == [("127.0.0.1", Role.PROBE, GAME)]
    assert "probe build 3 answered after" in capsys.readouterr().out
