from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult, TextContent

from rc3ds import discovery
from rc3ds.discovery import Console
from rc3ds.mcp_server import server
from rc3ds.protocol.messages import Role
from tests.test_cia import TITLE_ID, build_cia

TOOLS = {
    "discover_consoles",
    "console_info",
    "reserve_console",
    "release_console",
    "install_title",
    "launch_title",
    "delete_title",
    "push_file",
    "pull_file",
    "list_directory",
    "delete_path",
    "create_directory",
    "stop_game",
    "read_game_log",
    "take_screenshot",
    "play_input",
    "crash_report",
    "game_metrics",
    "game_state",
    "step_frames",
    "run_test",
    "reload_game",
    "run_game",
    "read_variables",
    "set_variable",
    "record_game",
    "rewind_game",
    "show_frames",
    "film_game",
    "profile_game",
    "blame_variable",
    "burst_frames",
    "debug_game",
    "replay_game",
}


def text(result: CallToolResult) -> str:
    return " ".join(block.text for block in result.content if isinstance(block, TextContent))


async def call(tool: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(tool, arguments or {})


def pretend_the_network_holds(monkeypatch: pytest.MonkeyPatch, *consoles: Console) -> None:
    async def fake_discover(timeout: float = 0, **options: object) -> list[Console]:
        return list(consoles)

    monkeypatch.delenv(discovery.HOST_VARIABLE, raising=False)
    monkeypatch.setattr(discovery, "discover", fake_discover)


@pytest.fixture
def host(simulator_port: int) -> str:
    return f"127.0.0.1:{simulator_port}"


@pytest.fixture
def game(tmp_path: Path) -> Path:
    path = tmp_path / "game.cia"
    path.write_bytes(build_cia())
    return path


def events(state: Path) -> list[str]:
    return (state / "events.log").read_text().splitlines()


async def test_lists_the_tools_with_their_hints() -> None:
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert set(tools) == TOOLS
    assert tools["console_info"].annotations is not None
    assert tools["console_info"].annotations.read_only_hint
    assert tools["delete_title"].annotations is not None
    assert tools["delete_title"].annotations.destructive_hint
    assert all(tools[name].description for name in TOOLS)


async def test_offers_nothing_that_has_a_session_keep_it_running() -> None:
    async with Client(server) as client:
        capabilities = client.server_capabilities

    assert capabilities.tools is not None
    assert capabilities.resources is not None
    assert capabilities.prompts is not None
    assert not capabilities.tools.list_changed
    assert not capabilities.resources.list_changed
    assert not capabilities.resources.subscribe
    assert not capabilities.prompts.list_changed
    assert not capabilities.experimental


async def test_console_info_describes_the_device(host: str) -> None:
    result = await call("console_info", {"host": host})

    assert not result.is_error
    assert result.structured_content is not None
    assert result.structured_content["model"] == "3DS XL"
    assert result.structured_content["luma_version"] == "13.4.0"
    assert result.structured_content["agent_title_id"] == "000400000F3D5A00"


async def test_install_reports_progress_and_can_launch(
    host: str, game: Path, simulator_state: Path
) -> None:
    reported: list[tuple[float, float | None]] = []

    async def record(progress: float, total: float | None, message: str | None) -> None:
        reported.append((progress, total))

    async with Client(server) as client:
        result = await client.call_tool(
            "install_title",
            {"cia_path": str(game), "launch": True, "host": host},
            progress_callback=record,
        )

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["title_id"] == f"{TITLE_ID:016X}"
    assert result.structured_content["launched"] is True
    assert reported[-1] == (game.stat().st_size, game.stat().st_size)
    assert events(simulator_state) == [f"install {game.stat().st_size}", f"launch {TITLE_ID:016x}"]


async def test_installing_the_agent_reports_the_build_that_answered_after(
    host: str, tmp_path: Path, simulator_state: Path
) -> None:
    agent = tmp_path / "rc3ds-agent.cia"
    agent.write_bytes(build_cia(0x000400000F3D5A00))

    result = await call("install_title", {"cia_path": str(agent), "launch": True, "host": host})

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["agent_restarted_as_build"] == 0
    assert result.structured_content["launched"] is False
    assert events(simulator_state)[-1] == "launch 000400000f3d5a00"


async def test_launch_can_hold_the_game_at_its_first_frame(
    host: str, simulator_state: Path
) -> None:
    launched = await call(
        "launch_title", {"title_id": "000400000F3D5000", "paused": True, "host": host}
    )

    assert text(launched) == "launched 000400000F3D5000, held at its first frame"
    assert events(simulator_state) == ["launch 000400000f3d5000 paused"]


async def test_launch_and_delete_take_hexadecimal_ids(host: str, simulator_state: Path) -> None:
    launched = await call("launch_title", {"title_id": "000400000F3D5000", "host": host})
    deleted = await call("delete_title", {"title_id": "0x000400000f3d5100", "host": host})

    assert not launched.is_error
    assert not deleted.is_error
    assert events(simulator_state) == ["launch 000400000f3d5000", "delete 000400000f3d5100"]


async def test_a_title_id_that_is_not_hexadecimal_is_refused(host: str) -> None:
    result = await call("launch_title", {"title_id": "pokemon", "host": host})

    assert result.is_error


async def test_a_refusal_from_the_device_is_an_error_result(
    host: str, game: Path, simulator_state: Path
) -> None:
    (simulator_state / "refuse-install").touch()

    result = await call("install_title", {"cia_path": str(game), "host": host})

    assert result.is_error
    assert "0xC8E083FC" in text(result)


async def test_a_file_that_is_not_a_cia_is_refused_before_connecting(
    host: str, tmp_path: Path, simulator_state: Path
) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_bytes(b"x" * 0x3000)

    result = await call("install_title", {"cia_path": str(notes), "host": host})

    assert result.is_error
    assert "not a CIA" in text(result)
    assert not (simulator_state / "events.log").exists()


async def test_a_missing_file_is_an_error_result(host: str, tmp_path: Path) -> None:
    result = await call("install_title", {"cia_path": str(tmp_path / "gone.cia"), "host": host})

    assert result.is_error
    assert "gone.cia" in text(result)


async def test_without_a_host_the_discovered_console_is_used(
    simulator_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = Console("127.0.0.1", simulator_port, Role.AGENT, 0, TITLE_ID, "simulator")
    pretend_the_network_holds(monkeypatch, found)

    result = await call("console_info")

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["address"] == "127.0.0.1"


async def test_without_a_host_and_no_console_around_the_error_says_what_to_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pretend_the_network_holds(monkeypatch)

    result = await call("console_info")

    assert result.is_error
    assert "RC3DS Agent app must be open" in text(result)


async def test_an_unreachable_console_is_an_error_result() -> None:
    result = await call("console_info", {"host": "127.0.0.1:1"})

    assert result.is_error
    assert "127.0.0.1" in text(result)


async def test_discover_consoles_lists_what_the_network_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pretend_the_network_holds(
        monkeypatch, Console("192.168.1.64", 33300, Role.AGENT, 95, TITLE_ID, "Sergio")
    )

    result = await call("discover_consoles")

    assert result.structured_content == {
        "result": [
            {
                "address": "192.168.1.64",
                "port": 33300,
                "name": "Sergio",
                "role": "agent",
                "build": 95,
                "title_id": f"{TITLE_ID:016X}",
                "others": [],
            }
        ]
    }


@pytest.fixture
def sd(simulator_state: Path) -> Path:
    return simulator_state / "sd"


async def test_push_file_reports_progress_and_keeps_the_name_for_a_directory(
    host: str, tmp_path: Path, sd: Path
) -> None:
    local = tmp_path / "save.bin"
    local.write_bytes(b"s" * 100_000)
    (sd / "saves").mkdir()
    reported: list[tuple[float, float | None]] = []

    async def record(progress: float, total: float | None, message: str | None) -> None:
        reported.append((progress, total))

    async with Client(server) as client:
        result = await client.call_tool(
            "push_file",
            {"local_path": str(local), "sd_path": "/saves/", "host": host},
            progress_callback=record,
        )

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["sd_path"] == "/saves/save.bin"
    assert result.structured_content["size_bytes"] == 100_000
    assert (sd / "saves" / "save.bin").read_bytes() == local.read_bytes()
    assert reported[-1] == (100_000, 100_000)


async def test_pull_file_writes_into_a_local_directory(host: str, tmp_path: Path, sd: Path) -> None:
    (sd / "log.txt").write_text("frame 1\n")
    downloads = tmp_path / "downloads"
    downloads.mkdir()

    result = await call(
        "pull_file", {"sd_path": "/log.txt", "local_path": str(downloads), "host": host}
    )

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["local_path"] == str(downloads / "log.txt")
    assert (downloads / "log.txt").read_text() == "frame 1\n"


async def test_list_directory_gives_kinds_and_sizes_by_name(host: str, sd: Path) -> None:
    (sd / "b.bin").write_bytes(b"x" * 1234)
    (sd / "A").mkdir()

    result = await call("list_directory", {"host": host})

    assert not result.is_error, text(result)
    assert result.structured_content == {
        "result": [
            {"name": "3ds", "kind": "directory", "size_bytes": 0},
            {"name": "A", "kind": "directory", "size_bytes": 0},
            {"name": "b.bin", "kind": "file", "size_bytes": 1234},
        ]
    }


async def test_create_directory_and_delete_path_change_the_card(host: str, sd: Path) -> None:
    (sd / "old.bin").touch()

    created = await call("create_directory", {"sd_path": "/saves", "host": host})
    deleted = await call("delete_path", {"sd_path": "/old.bin", "host": host})

    assert not created.is_error
    assert not deleted.is_error
    assert sorted(path.name for path in sd.iterdir()) == ["3ds", "saves"]


async def test_a_relative_sd_path_is_refused(host: str) -> None:
    result = await call("delete_path", {"sd_path": "saves", "host": host})

    assert result.is_error


async def test_a_missing_file_on_the_card_is_an_error_result(host: str, tmp_path: Path) -> None:
    result = await call(
        "pull_file", {"sd_path": "/nothing.bin", "local_path": str(tmp_path / "x"), "host": host}
    )

    assert result.is_error
    assert "operation_failed" in text(result)
    assert not (tmp_path / "x").exists()
