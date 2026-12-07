import base64
import struct
import subprocess
from pathlib import Path

import pytest
from mcp.types import CallToolResult, ImageContent

from rc3ds import symbols
from rc3ds.discovery import Console
from rc3ds.probe import Probe
from rc3ds.protocol.messages import LogReadResponse, Role
from tests.integration.test_mcp_server import call, text
from tests.integration.test_probe import (
    GAME,
    crash_the_game,
    pretend_the_console_comes_back_as,
)
from tests.test_symbols import ARM_BL, arm, fake_addr2line, write_elf


@pytest.fixture
def game(probe_port: int) -> str:
    return f"127.0.0.1:{probe_port}"


@pytest.fixture
def agent(simulator_port: int) -> str:
    return f"127.0.0.1:{simulator_port}"


def images(result: CallToolResult) -> list[tuple[int, int]]:
    """The width and height of each PNG in the result."""
    sizes = []
    for block in result.content:
        if isinstance(block, ImageContent):
            assert block.mime_type == "image/png"
            png = base64.b64decode(block.data)
            sizes.append(struct.unpack(">II", png[16:24]))
    return sizes


def a_console(role: Role, build: int = 147) -> Console:
    return Console("127.0.0.1", 33300, role, build, GAME, "console")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("stop_game", {}),
        ("read_game_log", {}),
        ("take_screenshot", {}),
        ("play_input", {"steps": ["a"]}),
        ("crash_report", {}),
    ],
)
async def test_the_game_tools_refuse_the_agent(
    agent: str, tool: str, arguments: dict[str, object]
) -> None:
    result = await call(tool, {**arguments, "host": agent})

    assert result.is_error
    assert "runs the agent, not a game built with the probe" in text(result)


async def test_stop_game_without_waiting_ends_the_game(
    game: str, probe_process: subprocess.Popen[str], simulator_state: Path
) -> None:
    result = await call("stop_game", {"wait": False, "host": game})

    assert not result.is_error, text(result)
    assert text(result) == f"stopped {GAME:016X}"
    assert probe_process.wait(timeout=5) == 0
    assert (simulator_state / "events.log").read_text() == "stop\n"


async def test_stop_game_waits_for_the_agent(game: str, monkeypatch: pytest.MonkeyPatch) -> None:
    waited = pretend_the_console_comes_back_as(monkeypatch, a_console(Role.AGENT))

    result = await call("stop_game", {"host": game})

    assert not result.is_error, text(result)
    assert text(result).startswith(f"stopped {GAME:016X}; agent build 147 answered after ")
    assert waited == [("127.0.0.1", Role.AGENT, None)]


async def test_stop_game_fails_when_the_agent_does_not_come_back(
    game: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pretend_the_console_comes_back_as(monkeypatch, None)

    result = await call("stop_game", {"host": game})

    assert result.is_error
    assert "no agent answered at 127.0.0.1" in text(result)


async def test_launch_title_can_wait_for_the_game(
    agent: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited = pretend_the_console_comes_back_as(monkeypatch, a_console(Role.PROBE, build=180))

    result = await call(
        "launch_title", {"title_id": f"{GAME:016X}", "wait_for_game": True, "host": agent}
    )

    assert not result.is_error, text(result)
    assert text(result).startswith(f"launched {GAME:016X}; probe build 180 answered after ")
    assert waited == [("127.0.0.1", Role.PROBE, GAME)]


async def test_the_log_reads_from_the_start_then_from_the_cursor(game: str) -> None:
    first = await call("read_game_log", {"host": game})
    assert first.structured_content is not None
    cursor = first.structured_content["next_cursor"]

    second = await call("read_game_log", {"cursor": cursor, "host": game})

    assert first.structured_content["text"].startswith("probe simulator ready\n")
    assert first.structured_content["lost_bytes"] == 0
    assert second.structured_content is not None
    assert second.structured_content["next_cursor"] >= cursor
    assert "probe simulator ready" not in second.structured_content["text"]


async def test_a_byte_that_is_not_utf8_is_replaced(
    game: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = {
        0: LogReadResponse(start=0, next=3, text=b"\xc3xy"),
        3: LogReadResponse(start=3, next=3, text=b""),
    }

    async def fake_read_log(self: Probe, cursor: int = 0) -> LogReadResponse:
        return replies[cursor]

    monkeypatch.setattr(Probe, "read_log", fake_read_log)

    result = await call("read_game_log", {"host": game})

    assert result.structured_content == {"text": "�xy", "next_cursor": 3, "lost_bytes": 0}


async def test_a_trailing_partial_character_is_left_for_the_next_call(
    game: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    encoded = "aé".encode()
    replies = {
        0: LogReadResponse(start=0, next=2, text=encoded[:2]),
        2: LogReadResponse(start=2, next=2, text=b""),
    }

    async def fake_read_log(self: Probe, cursor: int = 0) -> LogReadResponse:
        return replies[cursor]

    monkeypatch.setattr(Probe, "read_log", fake_read_log)

    result = await call("read_game_log", {"host": game})

    assert result.structured_content == {"text": "a", "next_cursor": 1, "lost_bytes": 0}


async def test_overwritten_output_is_counted(game: str, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = {
        5: LogReadResponse(start=105, next=110, text=b"later"),
        110: LogReadResponse(start=110, next=110, text=b""),
    }

    async def fake_read_log(self: Probe, cursor: int = 0) -> LogReadResponse:
        return replies[cursor]

    monkeypatch.setattr(Probe, "read_log", fake_read_log)

    result = await call("read_game_log", {"cursor": 5, "host": game})

    assert result.structured_content == {"text": "later", "next_cursor": 110, "lost_bytes": 100}


async def test_a_screenshot_comes_back_as_an_image(game: str) -> None:
    result = await call("take_screenshot", {"host": game})

    assert not result.is_error, text(result)
    assert images(result) == [(400, 480)]
    assert text(result).startswith("both screens, 400x480, in ")


async def test_a_screenshot_of_one_screen_can_be_saved(game: str, tmp_path: Path) -> None:
    saved = tmp_path / "bottom.png"

    result = await call(
        "take_screenshot", {"screen": "bottom", "save_to": str(saved), "host": game}
    )

    assert images(result) == [(320, 240)]
    assert f"saved to {saved}" in text(result)
    assert struct.unpack(">II", saved.read_bytes()[16:24]) == (320, 240)


async def test_play_input_says_what_it_played(game: str) -> None:
    result = await call("play_input", {"steps": ["a:3", "wait"], "host": game})

    assert not result.is_error, text(result)
    assert text(result).startswith("played 2 steps, 4 frames, in ")
    assert images(result) == []


async def test_play_input_can_return_at_once(game: str) -> None:
    result = await call("play_input", {"steps": ["a"], "wait": False, "host": game})

    assert text(result) == "playing 1 step, 1 frame"


async def test_play_input_can_end_with_a_screenshot(game: str) -> None:
    result = await call("play_input", {"steps": ["start"], "screenshot": True, "host": game})

    assert images(result) == [(400, 480)]


async def test_a_step_that_cannot_be_read_is_refused(game: str) -> None:
    result = await call("play_input", {"steps": ["jump"], "host": game})

    assert result.is_error
    assert "'jump' is not wait" in text(result)


async def test_no_steps_are_refused(game: str) -> None:
    result = await call("play_input", {"steps": [], "host": game})

    assert result.is_error


async def test_a_game_that_has_not_crashed_says_so(game: str) -> None:
    result = await call("crash_report", {"host": game})

    assert result.structured_content == {
        "crashed": False,
        "kind": None,
        "message": "",
        "report": "the game has not crashed",
    }


async def test_a_crash_is_reported(game: str, probe_port: int) -> None:
    await crash_the_game(probe_port, "y")

    result = await call("crash_report", {"host": game})

    assert result.structured_content is not None
    assert result.structured_content["crashed"] is True
    assert result.structured_content["kind"] == "assertion"
    assert result.structured_content["message"].startswith('assertion "tick < 3" failed')
    assert result.structured_content["report"].startswith("failed assertion\n")


async def test_a_crash_with_the_elf_names_source_lines(
    game: str, probe_port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elf = write_elf(tmp_path / "game.elf", {0x001001A0: arm(ARM_BL)})
    monkeypatch.setenv(symbols.ADDR2LINE_VARIABLE, str(fake_addr2line(tmp_path)))
    await crash_the_game(probe_port, "select")

    result = await call("crash_report", {"elf": str(elf), "host": game})

    assert result.structured_content is not None
    report = result.structured_content["report"]
    assert "pc  function_1002c8 at /src/game.c:712" in report
    assert "lr  function_1001a3 at /src/game.c:419" in report


async def test_an_elf_that_cannot_be_read_is_refused(game: str, tmp_path: Path) -> None:
    result = await call("crash_report", {"elf": str(tmp_path / "missing.elf"), "host": game})

    assert result.is_error
    assert "cannot read" in text(result)
