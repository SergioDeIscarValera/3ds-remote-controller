from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult

from rc3ds import cli, session, usage
from rc3ds.agent import Agent
from rc3ds.mcp_server import server
from rc3ds.sharing import Sharing
from rc3ds.usage import NAME_VARIABLE, ReservedError


def run(port: int, *arguments: str) -> int:
    return cli.main(["--host", f"127.0.0.1:{port}", *arguments])


@pytest.fixture
def name(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv(NAME_VARIABLE, "demo")
    return monkeypatch


def test_another_project_looks_at_a_reserved_console_but_changes_nothing(
    simulator_port: int, name: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(simulator_port, "reserve", "10", "--for", "an endurance test") == 0
    assert "the console is reserved by demo until" in capsys.readouterr().out
    name.setenv(NAME_VARIABLE, "musou")

    assert run(simulator_port, "ls") == 0
    assert run(simulator_port, "info") == 0
    assert "  reserved by demo until" in capsys.readouterr().out
    assert run(simulator_port, "mkdir", "/games") == 1
    refused = capsys.readouterr().err
    assert "reserved by demo until" in refused
    assert "10 min from now, for an endurance test" in refused
    assert "rc3ds release --force" in refused


def test_a_reservation_ends_when_who_made_it_says_or_when_forced(
    simulator_port: int, name: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(simulator_port, "reserve")
    name.setenv(NAME_VARIABLE, "musou")

    assert run(simulator_port, "release") == 0
    assert "musou has reserved no console" in capsys.readouterr().out
    assert run(simulator_port, "release", "--force") == 0
    assert "released: it was reserved by demo" in capsys.readouterr().out
    assert run(simulator_port, "mkdir", "/games") == 0


@pytest.mark.parametrize("minutes", ["0", "-1", "soon", "1441"])
def test_a_reservation_takes_a_time_that_makes_sense(simulator_port: int, minutes: str) -> None:
    with pytest.raises(SystemExit):
        run(simulator_port, "reserve", minutes)


async def test_a_program_that_shares_its_connection_lets_no_other_project_through(
    simulator_port: int, name: pytest.MonkeyPatch
) -> None:
    async with (
        await session.connect("127.0.0.1", simulator_port, "studio") as owner,
        Sharing(owner),
    ):
        assert owner.greeting is not None
        usage.Ledger(owner.greeting.console_id.hex()).reserve("demo", 5)
        name.setenv(NAME_VARIABLE, "musou")
        async with await session.connect("127.0.0.1", simulator_port, "other") as guest:
            assert guest.borrowed
            with pytest.raises(ReservedError):
                await Agent(guest).create_directory("/games")
            assert await Agent(guest).list_directory("/")


async def test_the_tools_reserve_and_tell_who_did(
    simulator_port: int, name: pytest.MonkeyPatch
) -> None:
    host = f"127.0.0.1:{simulator_port}"

    made = await call("reserve_console", {"minutes": 5, "purpose": "a soak", "host": host})
    name.setenv(NAME_VARIABLE, "musou")
    refused = await call("create_directory", {"sd_path": "/games", "host": host})
    info = await call("console_info", {"host": host})
    name.setenv(NAME_VARIABLE, "demo")
    released = await call("release_console", {"host": host})

    assert "reserved by demo until" in text(made)
    assert refused.is_error
    assert "for a soak" in text(refused)
    assert info.structured_content is not None
    assert "reserved by demo" in info.structured_content["others"][0]
    assert text(released).startswith("released: it was reserved by demo")


async def test_a_console_that_is_busy_tells_with_whom(
    simulator_port: int, name: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("rc3ds.connection.REPLY_TIMEOUT", 0.3)
    async with await session.connect("127.0.0.1", simulator_port, "first"):
        name.setenv(NAME_VARIABLE, "musou")
        with pytest.raises(TimeoutError, match="busy with another; demo may have it now"):
            await session.connect("127.0.0.1", simulator_port, "second")


async def call(tool: str, arguments: dict[str, Any]) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(tool, arguments)


def text(result: CallToolResult) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)
