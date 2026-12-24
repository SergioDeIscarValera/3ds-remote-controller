import asyncio
import base64
import struct
import subprocess
from pathlib import Path

import pytest
from mcp.types import CallToolResult, ImageContent

from rc3ds import session, symbols
from rc3ds.discovery import Console
from rc3ds.probe import Probe
from rc3ds.protocol.messages import FramesReadResponse, LogReadResponse, Role
from tests.integration.test_mcp_server import call, text
from tests.integration.test_probe import (
    GAME,
    crash_the_game,
    pretend_the_console_comes_back_as,
)
from tests.test_cia import build_cia
from tests.test_symbols import ARM_BL, arm, fake_places, write_elf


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
        ("read_game_log", {}),
        ("play_input", {"steps": ["a"]}),
        ("crash_report", {}),
        ("game_metrics", {}),
        ("game_state", {}),
        ("step_frames", {}),
        ("reload_game", {"elf": "game.elf"}),
        ("read_variables", {}),
        ("set_variable", {"name": "score", "value": "1"}),
    ],
)
async def test_the_game_tools_refuse_the_agent(
    agent: str, tool: str, arguments: dict[str, object]
) -> None:
    result = await call(tool, {**arguments, "host": agent})

    assert result.is_error
    assert "runs the agent, not a game built with the probe" in text(result)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("console_info", {}),
        ("install_title", {"cia_path": "game.cia"}),
        ("launch_title", {"title_id": "000400000F3D5B00"}),
        ("delete_title", {"title_id": "000400000F3D5B00"}),
    ],
)
async def test_the_agent_tools_say_a_game_runs(
    game: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, object],
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "game.cia").write_bytes(build_cia())

    result = await call(tool, {**arguments, "host": game})

    assert result.is_error
    assert f"runs the game {GAME:016X}, not the agent; stop_game ends it" in text(result)


async def test_the_file_tools_reach_the_card_while_a_game_runs(
    game: str, simulator_state: Path, tmp_path: Path
) -> None:
    saves = simulator_state / "sd" / "save.bin"
    saves.write_bytes(b"level 3")
    local = tmp_path / "save.bin"

    pulled = await call(
        "pull_file", {"sd_path": "/save.bin", "local_path": str(local), "host": game}
    )
    local.write_bytes(b"level 4")
    pushed = await call("push_file", {"local_path": str(local), "sd_path": "/", "host": game})

    assert not pulled.is_error, text(pulled)
    assert not pushed.is_error, text(pushed)
    assert saves.read_bytes() == b"level 4"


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


async def test_stop_game_has_nothing_to_do_when_the_agent_runs(agent: str) -> None:
    result = await call("stop_game", {"host": agent})

    assert not result.is_error, text(result)
    assert text(result) == "no game runs: the agent answers already"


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


async def test_a_screenshot_shows_the_agent_when_no_game_runs(agent: str) -> None:
    result = await call("take_screenshot", {"host": agent})

    assert not result.is_error, text(result)
    assert images(result) == [(400, 480)]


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


@pytest.mark.parametrize("tool", ["game_state", "game_metrics"])
async def test_what_reads_a_crashed_game_says_that_it_crashed(
    tool: str, game: str, probe_port: int
) -> None:
    await crash_the_game(probe_port, "y")

    result = await call(tool, {"host": game})

    assert result.structured_content is not None
    assert result.structured_content["crash"].startswith('assertion "tick < 3" failed')


async def test_a_crash_with_the_elf_names_source_lines(
    game: str, probe_port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elf = write_elf(tmp_path / "game.elf", {0x001001A0: arm(ARM_BL)})
    monkeypatch.setattr(symbols, "locate", fake_places)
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


async def test_game_metrics_times_the_frames_kept_and_reads_memory(game: str) -> None:
    await asyncio.sleep(0.2)

    result = await call("game_metrics", {"host": game})

    assert not result.is_error, text(result)
    data = result.structured_content
    assert data is not None
    assert data["frames"] >= 5
    assert data["gpu"] == {"p50_ms": 1.0, "p95_ms": 1.0, "p99_ms": 1.0, "max_ms": 1.0}
    assert data["frame"]["p50_ms"] >= data["cpu"]["p50_ms"]
    assert len(data["longest"]) == 5
    assert data["heap_used_bytes"] == 577_384
    assert data["vram_free_bytes"] == 5_715_456
    assert data["budgets"] == []
    assert data["all_budgets_held"] is True


async def test_game_metrics_can_time_the_seconds_to_come(game: str) -> None:
    result = await call("game_metrics", {"seconds": 0.3, "host": game})

    assert result.structured_content is not None
    assert 10 <= result.structured_content["frames"] <= 60


async def test_game_metrics_reports_each_budget_without_failing(game: str) -> None:
    await asyncio.sleep(0.2)

    result = await call("game_metrics", {"budgets": ["gpu.p50==1ms", "gpu.max<1ms"], "host": game})

    assert not result.is_error, text(result)
    assert result.structured_content is not None
    assert result.structured_content["budgets"] == [
        {"budget": "gpu.p50==1ms", "held": True, "measured": "1.000 ms"},
        {"budget": "gpu.max<1ms", "held": False, "measured": "1.000 ms"},
    ]
    assert result.structured_content["all_budgets_held"] is False


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        ({"budgets": ["fps>=60"]}, "'fps' is not one of"),
        ({"seconds": 20}, "less than or equal to 15"),
        ({"seconds": 0}, "greater than 0"),
    ],
)
async def test_game_metrics_refuses_what_it_cannot_measure(
    game: str, arguments: dict[str, object], complaint: str
) -> None:
    result = await call("game_metrics", {**arguments, "host": game})

    assert result.is_error
    assert complaint in text(result)


async def test_game_metrics_without_frames_has_no_times(
    game: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing_yet(self: Probe, cursor: int = 0) -> FramesReadResponse:
        return FramesReadResponse(start=0, next=0, frames=())

    monkeypatch.setattr(Probe, "read_metrics", nothing_yet)

    plain = await call("game_metrics", {"host": game})
    with_budget = await call("game_metrics", {"budgets": ["late==0"], "host": game})

    assert plain.structured_content is not None
    assert plain.structured_content["frames"] == 0
    assert plain.structured_content["frame"] is None
    assert with_budget.is_error
    assert "no frames were timed" in text(with_budget)


async def test_play_input_to_a_paused_game_is_queued(game: str, probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        await Probe(connection).pause()

    result = await call("play_input", {"steps": ["a"], "screenshot": True, "host": game})

    assert not result.is_error, text(result)
    assert (
        text(result)
        == "queued 1 step, 1 frame: the game is paused, so they play on the frames it steps"
    )
    assert images(result) == []


async def test_game_state_reads_every_value_the_game_watches(game: str) -> None:
    await asyncio.sleep(0.05)

    result = await call("game_state", {"host": game})

    assert not result.is_error, text(result)
    data = result.structured_content
    assert data is not None
    assert data["frame"] >= 1
    assert data["values"] == {
        "frames": data["values"]["frames"],
        "a_presses": 0,
        "busy": False,
        "speed": 1.5,
        "scene": "title",
    }


async def test_game_state_reads_the_values_named(game: str) -> None:
    result = await call("game_state", {"names": ["scene", "speed"], "host": game})

    assert result.structured_content is not None
    assert list(result.structured_content["values"].items()) == [("scene", "title"), ("speed", 1.5)]


async def test_game_state_refuses_a_value_the_game_does_not_watch(game: str) -> None:
    await asyncio.sleep(0.05)

    result = await call("game_state", {"names": ["level"], "host": game})

    assert result.is_error
    assert "does not watch a value named level; it watches frames" in text(result)


async def test_step_frames_pauses_steps_and_resumes_the_game(game: str) -> None:
    paused = await call("step_frames", {"action": "pause", "host": game})
    stepped = await call("step_frames", {"frames": 3, "host": game})
    state = await call("game_state", {"names": ["frames"], "host": game})
    resumed = await call("step_frames", {"action": "resume", "host": game})

    assert paused.structured_content is not None
    assert stepped.structured_content is not None
    assert resumed.structured_content is not None
    held_at = paused.structured_content["frame"]
    assert paused.structured_content["held"] is True
    assert stepped.structured_content == {"frame": held_at + 3, "held": True}
    assert state.structured_content == {
        "frame": held_at + 3,
        "values": {"frames": held_at + 3},
        "crash": None,
    }
    assert resumed.structured_content["held"] is False


@pytest.mark.parametrize(("frames", "complaint"), [(0, "greater than or equal to 1"), (-1, "")])
async def test_step_frames_refuses_a_step_of_no_frames(
    game: str, frames: int, complaint: str
) -> None:
    result = await call("step_frames", {"frames": frames, "host": game})

    assert result.is_error
    assert complaint in text(result)


async def test_run_test_runs_scenarios_and_says_why_one_failed(game: str, tmp_path: Path) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "a-holds.toml").write_text('[[steps]]\nuntil = "speed == 1.5"\n')
    (folder / "b-fails.toml").write_text('name = "too fast"\n[[steps]]\nexpect = "speed > 2"\n')
    results = tmp_path / "out"

    result = await call(
        "run_test", {"paths": [str(folder)], "artifacts": str(results), "host": game}
    )

    assert not result.is_error, text(result)
    data = result.structured_content
    assert data is not None
    assert (data["passed"], data["failed"]) == (1, 1)
    passed, failed = data["scenarios"]
    assert passed == {
        "name": "a-holds",
        "file": str(folder / "a-holds.toml"),
        "passed": True,
        "seconds": passed["seconds"],
        "failed_step": None,
        "failed_action": None,
        "reason": None,
        "crash": None,
        "screenshot": None,
        "last_output": "",
        "notes": [],
    }
    assert failed["name"] == "too fast"
    assert (failed["failed_step"], failed["failed_action"]) == (1, "expect speed > 2")
    assert failed["reason"].endswith("speed > 2 does not hold: speed is 1.5")
    assert failed["screenshot"] == str(results / "b-fails.failure.png")
    assert failed["last_output"].startswith("probe simulator ready")


async def test_run_test_records_golden_images_when_asked(game: str, tmp_path: Path) -> None:
    (tmp_path / "top.toml").write_text('[[steps]]\nscreenshot = "top.png"\nscreen = "top"\n')

    result = await call(
        "run_test", {"paths": [str(tmp_path)], "update_goldens": True, "host": game}
    )

    assert result.structured_content is not None
    assert result.structured_content["scenarios"][0]["notes"] == [
        f"recorded {tmp_path / 'top.png'} (400x240)"
    ]


@pytest.mark.parametrize(
    ("make", "complaint"),
    [
        (lambda folder: folder / "nowhere.toml", "no such file or directory"),
        (lambda folder: folder, "holds no .toml scenario"),
    ],
)
async def test_run_test_refuses_scenarios_it_cannot_find(
    game: str, tmp_path: Path, make: object, complaint: str
) -> None:
    path = make(tmp_path)  # type: ignore[operator]

    result = await call("run_test", {"paths": [str(path)], "host": game})

    assert result.is_error
    assert complaint in text(result)
