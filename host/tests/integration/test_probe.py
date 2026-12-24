import asyncio
import contextlib
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from itertools import pairwise
from pathlib import Path

import pytest

from rc3ds import (
    cli,
    connection,
    crash,
    discovery,
    golden,
    metrics,
    screenshot,
    session,
    state,
    symbols,
)
from rc3ds.agent import Agent
from rc3ds.discovery import Console
from rc3ds.input import KEY_TOUCH, parse_steps
from rc3ds.probe import FrameStalledError, InputStalledError, Probe
from rc3ds.protocol.messages import (
    CrashKind,
    CrashReportResponse,
    FrameControlResponse,
    FramesReadRequest,
    FramesReadResponse,
    InputStatusResponse,
    Role,
    ScreenChangesRequest,
    ScreenChangesResponse,
    ScreenshotEncoding,
)
from rc3ds.screens import Image, png
from rc3ds.screenshot import Mirror, Screenshot, read_changes
from tests.test_cia import build_cia
from tests.test_symbols import ARM_BL, arm, fake_places, write_elf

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
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        hello = await Probe(connection).hello()

    assert hello.role is Role.PROBE
    assert hello.title_id == GAME


def test_info_names_the_probe_and_asks_nothing_else(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "info") == 0

    assert capsys.readouterr().out.splitlines() == [f"probe    build 0, title {GAME:016X}"]


async def test_a_session_keeps_the_hello_it_began_with(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        assert connection.greeting is not None
        assert connection.greeting.role is Role.PROBE


@pytest.mark.parametrize(
    "command",
    [
        ["install", "game.cia"],
        ["launch", "000400000F3D5B00"],
        ["delete", "000400000F3D5B00"],
    ],
)
def test_the_agent_commands_say_a_game_runs(
    probe_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "game.cia").write_bytes(build_cia())

    assert run(probe_port, *command) == 1

    assert f"runs the game {GAME:016X}, not the agent: rc3ds stop ends it" in (
        capsys.readouterr().err
    )


def test_the_files_of_the_card_are_at_hand_while_a_game_runs(
    probe_port: int, simulator_state: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    level = tmp_path / "level.bin"
    level.write_bytes(b"a new level")
    back = tmp_path / "back.bin"

    assert run(probe_port, "mkdir", "/games") == 0
    assert run(probe_port, "push", str(level), "/games/") == 0
    assert (simulator_state / "sd" / "games" / "level.bin").read_bytes() == b"a new level"
    assert run(probe_port, "pull", "/games/level.bin", str(back)) == 0
    assert back.read_bytes() == b"a new level"
    capsys.readouterr()
    assert run(probe_port, "ls", "/games") == 0
    assert capsys.readouterr().out == "        11  level.bin\n"
    assert run(probe_port, "rm", "/games/level.bin") == 0
    assert not (simulator_state / "sd" / "games" / "level.bin").exists()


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


def test_stop_has_nothing_to_do_when_the_agent_runs(
    simulator_port: int, simulator_state: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(simulator_port, "stop") == 0

    assert capsys.readouterr().out == "no game runs: the agent answers already\n"
    assert not (simulator_state / "events.log").exists()


def test_launch_can_wait_for_the_games_probe(
    simulator_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    probe = Console("127.0.0.1", 33300, Role.PROBE, 3, GAME, "Sergio")
    waited = pretend_the_console_comes_back_as(monkeypatch, probe)

    assert run(simulator_port, "launch", f"{GAME:016X}", "--wait") == 0

    assert waited == [("127.0.0.1", Role.PROBE, GAME)]
    assert "probe build 3 answered after" in capsys.readouterr().out


async def test_the_log_reads_from_a_cursor(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        first = await probe.read_log()
        await asyncio.sleep(0.35)
        later = await probe.read_log(first.next)

    assert first.start == 0
    assert first.text.startswith(b"probe simulator ready\n")
    assert later.start == first.next
    assert later.next == first.next + len(later.text)
    assert b"tick " in later.text


def test_logs_prints_the_output_so_far(probe_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(probe_port, "logs") == 0

    assert capsys.readouterr().out.startswith("probe simulator ready\n")


def test_logs_follow_prints_until_the_game_ends(
    probe_port: int, probe_process: subprocess.Popen[str], capsys: pytest.CaptureFixture[str]
) -> None:
    exit_codes: list[int] = []
    following = threading.Thread(target=lambda: exit_codes.append(run(probe_port, "logs", "-f")))
    following.start()
    time.sleep(0.6)
    probe_process.terminate()
    following.join(timeout=10)

    captured = capsys.readouterr()
    assert exit_codes == [0]
    assert "tick 3\n" in captured.out
    assert "the game ended" in captured.err


@pytest.mark.parametrize("told", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_a_command_that_is_told_to_end_does_so_in_order(
    probe_port: int, told: signal.Signals
) -> None:
    following = subprocess.Popen(
        [sys.executable, "-m", "rc3ds.cli", "--host", f"127.0.0.1:{probe_port}", "logs", "-f"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    assert following.stdout is not None
    assert following.stdout.readline() == "probe simulator ready\n"
    following.send_signal(told)

    _, complaint = following.communicate(timeout=10)
    assert following.returncode == cli.INTERRUPTED
    assert complaint == ""


def test_logs_refuses_the_agent(simulator_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(simulator_port, "logs") == 1

    assert "not a game that links the probe" in capsys.readouterr().err


def test_a_second_client_is_told_the_probe_is_busy(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(connection, "REPLY_TIMEOUT", 0.3)
    with socket.create_connection(("127.0.0.1", probe_port), timeout=5):
        time.sleep(0.2)
        assert run(probe_port, "info") == 1

    assert "may be busy with another" in capsys.readouterr().err


def widen(value: int, bits: int) -> int:
    return (value << (8 - bits) | value >> (2 * bits - 8)) & 0xFF


def expected_top() -> bytes:
    return bytes(
        channel
        for y in range(240)
        for x in range(400)
        for channel in (x & 0xFF, y, 0x11 + (0x80 if x >= 256 else 0))
    )


def expected_bottom() -> bytes:
    return bytes(
        channel
        for y in range(240)
        for x in range(320)
        for channel in (widen(x & 31, 5), widen(y & 63, 6), widen(x // 32, 5))
    )


def png_size(path: Path) -> tuple[int, int]:
    width, height = struct.unpack(">II", path.read_bytes()[16:24])
    return width, height


def assert_shows_the_pattern(shot: Screenshot) -> None:
    assert (shot.top.width, shot.top.height) == (400, 240)
    assert (shot.bottom.width, shot.bottom.height) == (320, 240)
    assert shot.top.rgb == expected_top()
    assert shot.bottom.rgb == expected_bottom()
    assert shot.between_frames


async def test_a_screenshot_shows_both_screens_upright(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        assert_shows_the_pattern(await Probe(connection).screenshot())


@pytest.mark.parametrize("encoding", list(ScreenshotEncoding))
async def test_a_screenshot_comes_whole_from_builds_that_tell_no_changes(
    probe_port: int, encoding: ScreenshotEncoding
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        assert_shows_the_pattern(await screenshot.take_whole(connection, encoding))


async def test_a_mirror_keeps_what_did_not_change(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        mirror = Mirror()
        assert_shows_the_pattern(await mirror.look(connection))
        assert_shows_the_pattern(await mirror.look(connection))


def test_screenshot_saves_both_screens_stacked(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    saved = tmp_path / "shot.png"

    assert run(probe_port, "screenshot", str(saved)) == 0

    assert png_size(saved) == (400, 480)
    assert f"saved both screens to {saved} (400x480)" in capsys.readouterr().out


def test_screenshot_saves_one_screen_when_asked(probe_port: int, tmp_path: Path) -> None:
    saved = tmp_path / "bottom.png"

    assert run(probe_port, "screenshot", str(saved), "--screen", "bottom") == 0

    assert png_size(saved) == (320, 240)


def test_screenshot_shows_the_agent_when_no_game_runs(
    simulator_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    saved = tmp_path / "shot.png"

    assert run(simulator_port, "screenshot", str(saved)) == 0

    assert png_size(saved) == (400, 480)
    assert "half drawn" not in capsys.readouterr().err


INK, CARD, GOLD = (12, 11, 9), (21, 20, 17), (241, 195, 45)


def colour_at(image: Image, x: int, y: int) -> tuple[int, ...]:
    start = (y * image.width + x) * 3
    return tuple(image.rgb[start : start + 3])


async def test_the_agent_shows_its_own_screens_upright(simulator_port: int) -> None:
    async with await session.connect("127.0.0.1", simulator_port, "rc3ds tests") as connection:
        shot = await Agent(connection).screenshot()

    assert (shot.top.width, shot.top.height, shot.bottom.width) == (400, 240, 320)
    assert colour_at(shot.top, 0, 0) == INK
    assert colour_at(shot.top, 34, 20) == GOLD, "the logo's shell, top left"
    assert colour_at(shot.top, 30, 200) == CARD, "the state's panel, low on the screen"
    assert colour_at(shot.bottom, 0, 0) == INK
    assert shot.between_frames


def top_golden(path: Path, *, changed: int = 0) -> Path:
    """The simulator's top screen as a golden image, with its first pixels changed."""
    rgb = bytearray(expected_top())
    for pixel in range(changed):
        rgb[pixel * 3] ^= 0x40
    path.write_bytes(png(Image(400, 240, bytes(rgb))))
    return path


def test_screenshot_matches_its_golden_image_without_saving_another_file(
    probe_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    golden_file = top_golden(tmp_path / "top.png")

    assert run(probe_port, "screenshot", "--screen", "top", "--expect", str(golden_file)) == 0

    assert f"matches {golden_file}: 0 of 96000 pixels differ" in capsys.readouterr().out
    assert sorted(tmp_path.iterdir()) == [golden_file]


def test_screenshot_that_does_not_match_fails_and_shows_why(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golden_file = top_golden(tmp_path / "top.png", changed=3)
    actual_file, diff_file = golden.side_files(golden_file)

    assert run(probe_port, "screenshot", "--screen", "top", "--expect", str(golden_file)) == 1

    error = capsys.readouterr().err
    assert f"does not match {golden_file}: 3 of 96000 pixels differ, 0 allowed" in error
    assert "the largest channel difference is 64" in error
    assert golden.read_png(actual_file.read_bytes()).rgb == expected_top()
    assert golden.read_png(diff_file.read_bytes()).rgb[:9] == bytes((255, 0, 0)) * 3


@pytest.mark.parametrize(
    ("option", "enough", "too_little"),
    [
        ("--tolerance", "64", "63"),
        ("--max-different", "3", "2"),
        ("--ignore", "0,0,3,1", "1,0,2,1"),
    ],
)
def test_screenshot_can_allow_some_differences(
    probe_port: int, tmp_path: Path, option: str, enough: str, too_little: str
) -> None:
    golden_file = top_golden(tmp_path / "top.png", changed=3)

    command = ["screenshot", "--screen", "top", "--expect", str(golden_file), option]

    assert run(probe_port, *command, enough) == 0
    assert run(probe_port, *command, too_little) == 1


def test_screenshot_records_and_updates_its_golden_image(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golden_file = tmp_path / "goldens" / "both.png"

    assert run(probe_port, "screenshot", "--expect", str(golden_file)) == 1
    assert f"{golden_file} does not exist" in capsys.readouterr().err
    assert run(probe_port, "screenshot", "--expect", str(golden_file), "--update") == 0
    assert f"recorded {golden_file} (400x480)" in capsys.readouterr().out
    top_golden(golden_file, changed=1)
    assert run(probe_port, "screenshot", "--expect", str(golden_file), "--update") == 0

    assert f"updated {golden_file} (400x480)" in capsys.readouterr().out
    assert run(probe_port, "screenshot", str(tmp_path / "shot.png")) == 0
    assert golden_file.read_bytes() == (tmp_path / "shot.png").read_bytes()


def test_screenshot_saves_the_file_named_beside_the_check(probe_port: int, tmp_path: Path) -> None:
    golden_file = top_golden(tmp_path / "top.png")
    saved = tmp_path / "shot.png"

    assert (
        run(probe_port, "screenshot", str(saved), "--screen", "top", "--expect", str(golden_file))
        == 0
    )

    assert saved.read_bytes() == golden_file.read_bytes()


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        (["--tolerance", "4"], "need --expect GOLDEN"),
        (["--update"], "need --expect GOLDEN"),
        (["--expect", "{golden}", "--screen", "bottom"], "the golden image is 400x240"),
        (["--expect", "{golden}.missing"], "top.png.missing does not exist"),
    ],
)
def test_screenshot_refuses_a_check_it_cannot_make(
    probe_port: int,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    complaint: str,
) -> None:
    golden_file = top_golden(tmp_path / "top.png")
    filled = [argument.format(golden=golden_file) for argument in arguments]

    assert run(probe_port, "screenshot", str(tmp_path / "shot.png"), *filled) == 1

    assert complaint in capsys.readouterr().err
    assert not (tmp_path / "top.actual.png").exists()


@pytest.mark.parametrize(
    ("option", "value"),
    [("--tolerance", "256"), ("--max-different", "lots"), ("--ignore", "1,2,3")],
)
def test_screenshot_options_that_cannot_be_read_stop_the_command(
    option: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["screenshot", "--expect", "top.png", option, value])

    assert option in capsys.readouterr().err


async def test_screenshots_in_a_row_each_show_the_screens(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        shots = [await probe.screenshot() for _ in range(3)]

    assert all(shot.top.rgb == expected_top() for shot in shots)


SCAN_LINE = re.compile(r"scan (\d+) keys 0x([0-9A-F]{8}) touch (\d+),(\d+) circle (-?\d+),(-?\d+)")


async def scans_reported(probe: Probe) -> list[tuple[int, int, int, int, int, int]]:
    text, cursor = b"", 0
    while chunk := await probe.read_log(cursor):
        if not chunk.text:
            break
        text, cursor = text + chunk.text, chunk.next
    return [
        (int(scan), int(keys, 16), int(tx), int(ty), int(cx), int(cy))
        for scan, keys, tx, ty, cx, cy in SCAN_LINE.findall(text.decode())
    ]


async def test_played_steps_reach_the_game_for_their_frames(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["a:3", "wait", "a+b:2"]))
        await probe.wait_for_input()
        await asyncio.sleep(0.05)
        reported = await scans_reported(probe)

    keys = [entry[1] for entry in reported]
    assert keys == [0x1, 0x0, 0x3, 0x0]
    scans = [entry[0] for entry in reported]
    assert [later - earlier for earlier, later in pairwise(scans)] == [3, 1, 2]


async def test_the_state_read_after_input_has_played_shows_it(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        seen = []
        for _ in range(20):
            await probe.play_input(parse_steps(["wait", "a"]))
            await probe.wait_for_input()
            seen.append(state.read(await probe.read_state()).values["a_presses"])

    assert seen == list(range(1, 21))


async def test_touch_and_circle_steps_move_them(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["touch=160,120", "circle=0,156"]))
        await probe.wait_for_input()
        await asyncio.sleep(0.05)
        reported = await scans_reported(probe)

    assert [entry[1:] for entry in reported] == [
        (KEY_TOUCH, 160, 120, 0, 0),
        (0x40000000, 0, 0, 0, 156),
        (0, 0, 0, 0, 0),
    ]


async def test_a_game_that_reads_no_input_is_reported(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def frozen_status(self: Probe) -> InputStatusResponse:
        return InputStatusResponse(remaining_frames=5, scans=40)

    monkeypatch.setattr(Probe, "input_status", frozen_status)
    monkeypatch.setattr("rc3ds.probe.FRAMES_WITHOUT_INPUT", 2)
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        with pytest.raises(InputStalledError, match=r"read no input for 0\.1 s, with 5 frames"):
            await Probe(connection).wait_for_input(stall_seconds=0.1)


def in_one_frame(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """A game that reads its input again only once it has been in its frame for so long."""
    ends = time.monotonic() + seconds

    async def input_status(self: Probe) -> InputStatusResponse:
        ended = time.monotonic() > ends
        return InputStatusResponse(remaining_frames=0 if ended else 1, scans=41 if ended else 40)

    async def frame_control(self: Probe, *arguments: object) -> FrameControlResponse:
        frame = 7 + round(max(0, time.monotonic() - ends) * 60)
        return FrameControlResponse(held=0, frame=frame, to_run=0xFFFFFFFF)

    monkeypatch.setattr(Probe, "input_status", input_status)
    monkeypatch.setattr(Probe, "frame_control", frame_control)


async def test_a_game_may_take_long_over_the_frame_that_reads_the_input(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        in_one_frame(monkeypatch, seconds=0.5)
        await Probe(connection).wait_for_input(stall_seconds=0.1)


async def test_a_game_that_never_leaves_its_frame_is_given_up_on(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        in_one_frame(monkeypatch, seconds=60)
        with pytest.raises(InputStalledError, match=r"in frame 7 for 0\.3 s, with 1 frame of"):
            await Probe(connection).wait_for_input(frame_seconds=0.3)


async def test_input_that_a_pause_cuts_short_is_told_soon(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["a:500"]))
        waiting = asyncio.create_task(probe.plays_out_input())
        await asyncio.sleep(0.05)
        started = time.monotonic()
        await probe.pause()

        assert not await waiting
        assert time.monotonic() - started < 2


async def test_input_that_a_crash_cuts_short_says_so_at_once(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["y", "wait:500"]))
        started = time.monotonic()
        with pytest.raises(InputStalledError, match=r"the game crashed, with \d+ frames of input"):
            await probe.wait_for_input()

    assert time.monotonic() - started < 2


async def test_a_picture_at_leisure_keeps_no_other_request_waiting(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.pause()
        exact, exact_block = await read_changes(connection, 0)
        answered: list[str] = []

        async def look() -> tuple[ScreenChangesResponse, bytes]:
            seen = await read_changes(connection, 0, at_leisure=True)
            answered.append("picture")
            return seen

        async def ask() -> None:
            await probe.frame_control()
            answered.append("status")

        (changes, block), _ = await asyncio.gather(look(), ask())

        assert answered == ["status", "picture"]
        assert (changes.picture, block) == (exact.picture, exact_block)


async def test_a_host_that_leaves_before_its_picture_is_made_harms_nobody(probe_port: int) -> None:
    for _ in range(5):
        async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
            wanted = ScreenChangesRequest(0, 1)
            connection.post(wanted, ScreenChangesResponse).cancel()

    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        assert (await Mirror().look(connection)).between_frames


@pytest.mark.parametrize("held", [True, False])
async def test_input_that_stops_as_another_holds_the_game_is_no_fault_of_it(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, held: bool
) -> None:
    async def stall(self: Probe, **_: float) -> None:
        if held:
            await self.pause()
        raise InputStalledError("the game read no input")

    monkeypatch.setattr(Probe, "wait_for_input", stall)
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        with contextlib.nullcontext() if held else pytest.raises(InputStalledError):
            assert not await Probe(connection).plays_out_input()


def test_input_plays_the_steps_and_says_how_many(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "input", "a:3", "wait", "b") == 0

    assert "played 3 steps, 5 frames, in " in capsys.readouterr().out


def test_input_counts_one_step_and_one_frame_in_the_singular(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "input", "a", "--no-wait") == 0

    assert capsys.readouterr().out == "playing 1 step, 1 frame\n"


def test_input_can_end_with_a_screenshot(probe_port: int, tmp_path: Path) -> None:
    saved = tmp_path / "after.png"

    assert run(probe_port, "input", "start", "--screenshot", str(saved)) == 0

    assert png_size(saved) == (400, 480)


def test_input_refuses_the_agent(simulator_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(simulator_port, "input", "a") == 1

    assert "not a game that links the probe" in capsys.readouterr().err


async def crash_the_game(port: int, button: str) -> CrashReportResponse | None:
    async with await session.connect("127.0.0.1", port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps([button]))
        await probe.wait_for_input()
        return await probe.crash_report()


async def test_a_game_that_has_not_crashed_reports_nothing(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        assert await Probe(connection).crash_report() is None


async def test_a_crash_reports_where_it_happened_and_the_stack(probe_port: int) -> None:
    report = await crash_the_game(probe_port, "select")

    assert report is not None
    assert report.kind is CrashKind.DATA_ABORT
    assert (report.fault_address, report.status) == (0, 0x805)
    assert (report.pc, report.lr, report.sp) == (0x001002C8, 0x001001A4, 0x0FFFFF00)
    assert crash.general_registers(report)[:3] == (0, 0x11111111, 0x22222222)
    assert crash.stack_words(report)[:4] == (0, 1, 2, 0x00100300)
    assert report.message == ""


async def test_a_failed_assertion_reports_its_message(probe_port: int) -> None:
    report = await crash_the_game(probe_port, "y")

    assert report is not None
    assert report.kind is CrashKind.ASSERTION
    assert report.message == 'assertion "tick < 3" failed: file "probe_main.c", line 1'


async def test_a_crashed_game_can_still_be_stopped(
    probe_port: int, probe_process: subprocess.Popen[str], simulator_state: Path
) -> None:
    await crash_the_game(probe_port, "select")

    assert await asyncio.to_thread(run, probe_port, "stop", "--no-wait") == 0
    assert await asyncio.to_thread(probe_process.wait, 5) == 0
    assert (simulator_state / "events.log").read_text() == "stop\n"


def test_crash_says_when_the_game_has_not_crashed(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "crash") == 0

    assert capsys.readouterr().out == "the game has not crashed\n"


@pytest.mark.parametrize("command", ["state", "metrics"])
async def test_what_reads_a_crashed_game_says_that_it_crashed(
    command: str, probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    await crash_the_game(probe_port, "y")

    assert await asyncio.to_thread(run, probe_port, command) == 0

    told = capsys.readouterr().err
    assert told.startswith("the game crashed, rc3ds crash tells more: assertion")


async def test_a_crash_in_the_first_frame_ends_the_wait_for_the_main_loop(probe_port: int) -> None:
    await crash_the_game(probe_port, "select")

    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        with pytest.raises(FrameStalledError, match="the game crashed in its first frame"):
            await Probe(connection).wait_for_main_loop()


async def test_crash_prints_the_report(probe_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    await crash_the_game(probe_port, "select")

    assert await asyncio.to_thread(run, probe_port, "crash") == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [
        "data abort: the CPU read or wrote an address it cannot reach",
        "fault address 0x00000000, status 0x805",
    ]
    assert "0x0fffff00  00000000 00000001 00000002 00100300" in lines


def test_crash_refuses_the_agent(simulator_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(simulator_port, "crash") == 1

    assert "not a game that links the probe" in capsys.readouterr().err


async def test_crash_with_the_elf_names_the_source_lines(
    probe_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    elf = write_elf(
        tmp_path / "game.elf",
        {address - 4: arm(ARM_BL) for address in (0x001001A4, 0x00100300, 0x00100700)},
    )
    monkeypatch.setattr(symbols, "locate", fake_places)
    await crash_the_game(probe_port, "select")

    assert await asyncio.to_thread(run, probe_port, "crash", "--elf", str(elf)) == 0

    lines = capsys.readouterr().out.splitlines()
    start = lines.index("pc  function_1002c8 at /src/game.c:712")
    assert lines[start + 1 : start + 6] == [
        "lr  function_1001a3 at /src/game.c:419",
        "",
        "return addresses on the stack, innermost first; "
        "some may be left over from calls that already returned:",
        "0x0fffff0c  0x00100300  function_1002ff at /src/game.c:767",
        "0x0fffff1c  0x00100700  function_1006ff at /src/game.c:1791",
    ]


def test_crash_with_an_unreadable_elf_fails_before_asking(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "crash", "--elf", str(tmp_path / "missing.elf")) == 1

    assert "cannot read" in capsys.readouterr().err


async def test_the_game_times_its_frames_from_a_cursor(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await asyncio.sleep(0.2)
        first = await probe.read_metrics()
        await asyncio.sleep(0.1)
        later = await probe.read_metrics(first.next)

    assert first.start == 0
    assert len(first.frames) == first.next >= 5
    assert later.start == first.next
    assert later.next == later.start + len(later.frames)
    frame_times = sorted(frame.frame_us for frame in first.frames)
    assert 5_000 <= frame_times[len(frame_times) // 2] <= 50_000
    assert all(frame.cpu_us <= frame.frame_us for frame in first.frames)
    assert {frame.gpu_us for frame in first.frames} == {1000}
    assert {frame.due for frame in first.frames[1:]} == {1}


async def test_an_older_probe_tells_its_frames_without_their_pace(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    unknown = 0x7FFF
    monkeypatch.setattr(FramesReadRequest, "TYPE", unknown)
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await asyncio.sleep(0.1)
        first = await probe.read_metrics()
        later = await probe.read_metrics(first.next)

    assert first.frames
    assert {(frame.due, frame.took) for frame in first.frames} == {(0, 0)}
    assert later.start == first.next


async def test_busy_work_shows_as_cpu_time(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["x"]))
        await probe.wait_for_input()
        cursor = (await probe.read_metrics(0xFFFFFFFF)).next
        await asyncio.sleep(0.2)
        busy = await probe.read_metrics(cursor)

    assert len(busy.frames) >= 5
    assert sorted(frame.cpu_us for frame in busy.frames)[len(busy.frames) // 2] >= 3_000


def test_metrics_summarises_the_frames_kept(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    time.sleep(0.2)

    assert run(probe_port, "metrics") == 0

    lines = capsys.readouterr().out.splitlines()
    assert re.fullmatch(r"\d+ frames over \d+\.\d\d s, \d+\.\d fps, \d+ late \(.*\)", lines[0])
    assert lines[3].startswith("frame ")
    assert lines[4].startswith("cpu ")
    assert lines[5] == "gpu       1.00     1.00     1.00     1.00"
    assert lines[7] == "longest frames:"
    assert lines[-3:] == [
        "heap  564 KiB in use of 24.0 MiB",
        "linear  30.5 MiB free of 32.0 MiB",
        "VRAM  5.5 MiB free",
    ]


def test_metrics_can_time_the_seconds_to_come(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "metrics", "--seconds", "0.3") == 0

    frames = int(capsys.readouterr().out.split()[0])
    assert 10 <= frames <= 60


@pytest.mark.parametrize("seconds", ["0", "-1", "16", "soon"])
def test_metrics_refuses_seconds_out_of_reach(
    seconds: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli.main(["metrics", "--seconds", seconds])

    assert exit_.value.code == 2
    assert "--seconds" in capsys.readouterr().err


def test_metrics_says_when_no_frame_was_timed(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def nothing_yet(self: Probe, cursor: int = 0) -> FramesReadResponse:
        return FramesReadResponse(start=0, next=0, frames=())

    monkeypatch.setattr(Probe, "read_metrics", nothing_yet)

    assert run(probe_port, "metrics") == 0

    out = capsys.readouterr().out
    assert out.startswith("no frames timed yet")
    assert out.endswith("VRAM  5.5 MiB free\n")


def test_metrics_refuses_the_agent(simulator_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(simulator_port, "metrics") == 1

    assert "not a game that links the probe" in capsys.readouterr().err


async def test_the_game_reports_its_memory(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        memory = await Probe(connection).memory_status()

    assert memory.heap_used == 577_384
    assert memory.linear_size == 32 << 20
    assert memory.vram_free == 5_715_456


def test_metrics_checks_budgets_that_hold(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    budgets = ["gpu.p50==1ms", "heap_used<1MiB", "vram_free>5MiB"]
    time.sleep(0.2)

    assert run(probe_port, "metrics", *(f"--assert={budget}" for budget in budgets)) == 0

    assert capsys.readouterr().out.splitlines()[-3:] == [
        "ok    gpu.p50==1ms: 1.000 ms",
        "ok    heap_used<1MiB: 564 KiB (577384 B)",
        "ok    vram_free>5MiB: 5.5 MiB (5715456 B)",
    ]


def test_metrics_fails_when_a_budget_does_not_hold(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    time.sleep(0.2)

    assert run(probe_port, "metrics", "--assert", "gpu.max<1ms", "--assert", "late>=0") == 1

    captured = capsys.readouterr()
    assert "FAIL  gpu.max<1ms: 1.000 ms" in captured.out.splitlines()
    assert captured.err == "rc3ds: 1 of 2 budgets failed\n"


def test_metrics_refuses_a_budget_it_cannot_read(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli.main(["metrics", "--assert", "fps>=60"])

    assert exit_.value.code == 2
    assert "'fps' is not one of" in capsys.readouterr().err


def test_metrics_fails_budgets_without_frames(
    probe_port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def nothing_yet(self: Probe, cursor: int = 0) -> FramesReadResponse:
        return FramesReadResponse(start=0, next=0, frames=())

    monkeypatch.setattr(Probe, "read_metrics", nothing_yet)

    assert run(probe_port, "metrics", "--assert", "late==0") == 1

    assert "no frames were timed to check the budgets against" in capsys.readouterr().err


async def read_state(port: int) -> state.State:
    async with await session.connect("127.0.0.1", port, "rc3ds tests") as connection:
        return state.read(await Probe(connection).read_state())


async def test_the_game_serves_the_values_it_watches(probe_port: int) -> None:
    await asyncio.sleep(0.1)

    first = await read_state(probe_port)
    await asyncio.sleep(0.1)
    later = await read_state(probe_port)

    assert list(first.values) == ["frames", "a_presses", "busy", "speed", "scene"]
    assert first.values["frames"] == first.frame
    assert first.values["a_presses"] == 0
    assert first.values["busy"] is False
    assert first.values["speed"] == 1.5
    assert first.values["scene"] == "title"
    assert later.frame > first.frame


async def test_the_values_follow_the_game(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.play_input(parse_steps(["a", "wait", "a", "x", "wait"]))
        await probe.wait_for_input()
        await asyncio.sleep(0.05)
        after = state.read(await probe.read_state())

    assert after.values["a_presses"] == 2
    assert after.values["busy"] is True
    assert after.values["scene"] == "playing"


def test_state_prints_the_values_asked_for(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    time.sleep(0.1)

    assert run(probe_port, "state", "scene", "speed") == 0

    lines = capsys.readouterr().out.splitlines()
    assert re.fullmatch(r"frame \d+", lines[0])
    assert lines[1:] == ['scene = "title"', "speed = 1.5"]


def test_state_refuses_a_value_the_game_does_not_watch(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    time.sleep(0.1)

    assert run(probe_port, "state", "level") == 1

    assert capsys.readouterr().err == (
        "rc3ds: the game does not watch a value named level; "
        "it watches frames, a_presses, busy, speed, scene\n"
    )


def test_state_refuses_the_agent(simulator_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(simulator_port, "state") == 1

    assert "not a game that links the probe" in capsys.readouterr().err


async def test_a_paused_game_holds_its_frame_and_state(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        held = await probe.pause()
        await asyncio.sleep(0.2)
        later = await probe.frame_control()
        watched = state.read(await probe.read_state())
        await probe.resume()

    assert held.held
    assert held.to_run == 0
    assert later.held
    assert later.frame == held.frame
    assert watched.frame == held.frame
    assert watched.values["frames"] == held.frame


async def test_a_step_runs_exactly_its_frames(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        start = (await probe.pause()).frame
        one = await probe.step()
        four = await probe.step(3)
        watched = state.read(await probe.read_state())
        await probe.resume()

    assert one.frame == start + 1
    assert four.frame == start + 4
    assert watched.values["frames"] == start + 4


async def test_input_played_while_held_waits_for_the_frames_that_read_it(
    probe_port: int,
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.pause()
        await probe.play_input(parse_steps(["a", "wait", "a"]))
        await asyncio.sleep(0.1)
        before = state.read(await probe.read_state())
        await probe.step(1)
        after_one = state.read(await probe.read_state())
        await probe.step(2)
        after_three = state.read(await probe.read_state())
        await probe.resume()

    assert before.values["a_presses"] == 0
    assert after_one.values["a_presses"] == 1
    assert after_three.values["a_presses"] == 2


async def test_a_held_game_still_answers_and_stops(
    probe_port: int, probe_process: subprocess.Popen[str]
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.pause()
        shot = await probe.screenshot()
        await probe.stop()

    assert (shot.top.width, shot.bottom.width) == (400, 320)
    assert probe_process.wait(timeout=5) == 0


async def test_a_game_that_starts_no_frame_stalls_the_step(probe_port: int) -> None:
    await crash_the_game(probe_port, "y")

    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        with pytest.raises(FrameStalledError, match=r"started no frame for 0\.05 s"):
            await Probe(connection).step(2, stall_seconds=0.05)
        with pytest.raises(FrameStalledError, match="the game crashed in frame"):
            await Probe(connection).step(2)


async def test_a_step_of_no_frames_is_refused_before_sending(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        with pytest.raises(ValueError, match="a step runs 1 to"):
            await Probe(connection).step(0)


async def test_the_held_frame_is_left_out_of_the_metrics(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await asyncio.sleep(0.1)
        await probe.pause()
        await asyncio.sleep(0.3)
        await probe.resume()
        await asyncio.sleep(0.1)
        timed = await probe.read_metrics()

    summary = metrics.summarize(timed.start, timed.frames)
    assert summary is not None
    assert summary.held == 1
    assert summary.frame.max < 100_000


def test_pause_step_and_resume_say_where_the_game_is(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "pause") == 0
    held = int(capsys.readouterr().out.split()[-1])

    assert run(probe_port, "step") == 0
    assert capsys.readouterr().out == f"held at frame {held + 1}\n"
    assert run(probe_port, "step", "5") == 0
    assert capsys.readouterr().out == f"held at frame {held + 6}\n"
    assert run(probe_port, "resume") == 0
    assert capsys.readouterr().out == f"running from frame {held + 6}\n"


def test_step_refuses_no_frames(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        cli.main(["step", "0"])

    assert exit_.value.code == 2
    assert "a step runs 1 to 4294967294 frames" in capsys.readouterr().err


def test_input_to_a_paused_game_is_queued_for_its_steps(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(probe_port, "pause") == 0

    assert run(probe_port, "input", "a", "wait", "a") == 0

    assert capsys.readouterr().out.splitlines()[-1] == (
        "queued 3 steps, 3 frames: the game is paused, so they play on the frames it steps"
    )
    assert run(probe_port, "step", "3") == 0
    assert run(probe_port, "state", "a_presses") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "a_presses = 2"


async def test_a_game_reaches_its_main_loop_once_it_ran_a_frame(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.wait_for_main_loop()
        watched = state.read(await probe.read_state())

    assert watched.values["scene"] == "title"


async def test_a_held_game_is_in_its_main_loop(probe_port: int) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        probe = Probe(connection)
        await probe.pause()

        await probe.wait_for_main_loop(timeout=0.01)


async def test_a_game_still_loading_is_waited_for_then_given_up_on(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def loading(self: Probe, *arguments: object) -> FrameControlResponse:
        return FrameControlResponse(held=0, frame=0, to_run=0xFFFFFFFF)

    monkeypatch.setattr(Probe, "frame_control", loading)
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        started = time.monotonic()
        with pytest.raises(FrameStalledError, match=r"did not reach its main loop in 0\.2 s"):
            await Probe(connection).wait_for_main_loop(timeout=0.2)

    assert 0.2 <= time.monotonic() - started < 1
