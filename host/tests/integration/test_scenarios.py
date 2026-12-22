import asyncio
import shutil
import socket
import subprocess
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from rc3ds import cli, discovery, golden
from rc3ds.builds import Builds
from rc3ds.discovery import Console
from rc3ds.protocol.messages import Role
from rc3ds.runner import Result, Runner
from rc3ds.scenario import load
from rc3ds.screens import Image, png
from tests.integration.test_probe import GAME, expected_top
from tests.machine import RELOAD_GAMES


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with a build in the game's memory."""
    state = tmp_path_factory.mktemp("simulator")
    shutil.copy(RELOAD_GAMES / "first.elf", state / "game.elf")
    return state


def scenario(directory: Path, text: str, name: str = "title") -> Path:
    file = directory / f"{name}.toml"
    file.write_text(text)
    return file


async def run_one(
    port: int, file: Path, *, update_goldens: bool = False, in_place: bool = False
) -> Result:
    runner = Runner(
        "127.0.0.1",
        port,
        file.parent / "results",
        update_goldens=update_goldens,
        in_place=in_place,
    )
    return await runner.run(load(file))


def consoles_come_back(
    monkeypatch: pytest.MonkeyPatch,
    agent_port: int,
    probe_port: int,
    leaving: subprocess.Popen[str] | None = None,
) -> list[tuple[Role, int | None]]:
    """Discovery finds the agent simulator for the agent, once the game leaving has exited as
    it does on a console, and the probe simulator for a game."""
    waited: list[tuple[Role, int | None]] = []

    async def fake_wait_for(
        address: str, role: Role, *, title_id: int | None = None, **options: object
    ) -> Console:
        waited.append((role, title_id))
        if role is Role.AGENT and leaving is not None:
            await asyncio.to_thread(leaving.wait, 5)
        port = probe_port if role is Role.PROBE else agent_port
        return Console(address, port, role, 0, title_id or 0, "simulator")

    monkeypatch.setattr(discovery, "wait_for", fake_wait_for)
    return waited


PLAYS = """
name = "A starts the game"

[[steps]]
expect = ['scene == "title"', "a_presses == 0", "speed == 1.5"]

[[steps]]
input = ["a:2"]

[[steps]]
until = 'scene == "playing"'
timeout = 2

[[steps]]
expect = ["a_presses == 1", "busy == false"]

[[steps]]
log = "scan"

[[steps]]
screenshot = "top.png"
screen = "top"

[[steps]]
metrics = ["frame.p95<=100ms"]
seconds = 0.3
"""


async def test_a_scenario_whose_checks_hold_passes(probe_port: int, tmp_path: Path) -> None:
    (tmp_path / "top.png").write_bytes(png(Image(400, 240, expected_top())))

    result = await run_one(probe_port, scenario(tmp_path, PLAYS))

    assert result.failure is None
    assert result.passed
    assert result.scenario.name == "A starts the game"
    assert not (tmp_path / "results").exists()


RESTARTS = f"""
[[steps]]
launch = "{GAME:016X}"
paused = true

[[steps]]
expect = ["a_presses == 0", 'scene == "title"']

[[steps]]
input = ["a"]

[[steps]]
step = 2

[[steps]]
expect = ["a_presses == 1", 'scene == "playing"']
"""


async def test_a_game_that_runs_starts_over_in_place(
    probe_port: int, simulator_state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited = consoles_come_back(monkeypatch, 0, probe_port)
    Builds(GAME).keep(simulator_state / "game.elf")
    file = scenario(tmp_path, RESTARTS)

    results = [await run_one(probe_port, file, in_place=True) for _ in range(3)]

    assert [result.failure for result in results] == [None] * 3
    assert waited == []


async def test_a_game_that_cannot_start_over_is_launched(
    probe_process: subprocess.Popen[str],
    probe_port: int,
    simulator_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited = consoles_come_back(monkeypatch, simulator_port, probe_port, probe_process)

    result = await run_one(probe_port, scenario(tmp_path, RESTARTS), in_place=True)

    assert waited == [(Role.AGENT, None), (Role.PROBE, GAME)]
    assert "cannot start over in place" in result.notes[0]


async def test_the_first_check_that_fails_ends_the_scenario_and_says_why(
    probe_port: int, tmp_path: Path
) -> None:
    file = scenario(
        tmp_path,
        """
[[steps]]
input = ["a"]

[[steps]]
expect = ["a_presses == 2", 'scene == "playing"', "speed > 2"]

[[steps]]
stop = true
""",
    )

    result = await run_one(probe_port, file)

    failure = result.failure
    assert failure is not None
    assert (failure.step, failure.action) == (
        2,
        'expect a_presses == 2, scene == "playing", speed > 2',
    )
    assert failure.reason.startswith("at frame ")
    assert failure.reason.endswith(
        "a_presses == 2 does not hold: a_presses is 1; speed > 2 does not hold: speed is 1.5"
    )
    assert failure.crash is None
    assert failure.screenshot == tmp_path / "results" / "title.failure.png"
    assert golden.read_png(failure.screenshot.read_bytes()).height == 480
    assert "scan " in failure.log
    assert failure.log.startswith("probe simulator ready\nscan ")


async def test_a_crash_is_reported_with_the_step_it_broke(probe_port: int, tmp_path: Path) -> None:
    file = scenario(tmp_path, '[[steps]]\ninput = ["select"]\n\n[[steps]]\nstep = 1\n')

    result = await run_one(probe_port, file)

    assert result.failure is not None
    assert result.failure.step == 2
    assert result.failure.crash is not None
    assert result.failure.crash.startswith("data abort")


async def test_a_crash_ends_a_wait_at_once(probe_port: int, tmp_path: Path) -> None:
    file = scenario(
        tmp_path, '[[steps]]\ninput = ["select"]\n\n[[steps]]\nuntil = "frames < 0"\ntimeout = 30\n'
    )

    result = await run_one(probe_port, file)

    assert result.failure is not None
    assert result.failure.reason.startswith("the game crashed while frames < 0 does not hold")
    assert result.failure.crash is not None
    assert result.seconds < 5


async def test_a_held_game_is_stepped_until_the_condition_holds(
    probe_port: int, tmp_path: Path
) -> None:
    file = scenario(
        tmp_path,
        """
[[steps]]
pause = true

[[steps]]
input = ["wait:4", "a"]

[[steps]]
until = "a_presses == 1"
timeout = 5

[[steps]]
expect = ['scene == "playing"']

[[steps]]
step = 3

[[steps]]
resume = true
""",
    )

    result = await run_one(probe_port, file)

    assert result.failure is None


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        ('until = "a_presses == 1"\ntimeout = 0.3', "after 0.3 s, a_presses == 1 does not hold"),
        ('until = "level == 1"\ntimeout = 0.2', "after 0.2 s, the game does not watch a value"),
        ('log = "never said"\ntimeout = 0.2', "after 0.2 s, 'never said' is not in the game's"),
        ('expect = "level == 1"', "does not watch a value named level"),
        ('metrics = "frame.p95<=1us"\nseconds = 0.3', "1 of 1 budgets failed: frame.p95<=1us"),
        ('screenshot = "missing.png"', "missing.png does not exist; --update records"),
    ],
)
async def test_a_step_that_fails_says_why(
    probe_port: int, tmp_path: Path, step: str, reason: str
) -> None:
    result = await run_one(probe_port, scenario(tmp_path, f"[[steps]]\n{step}\n"))

    assert result.failure is not None
    assert reason in result.failure.reason


async def test_a_held_game_has_no_frames_to_measure(probe_port: int, tmp_path: Path) -> None:
    file = scenario(
        tmp_path, '[[steps]]\npause = true\n\n[[steps]]\nmetrics = "late==0"\nseconds = 0.3\n'
    )

    result = await run_one(probe_port, file)

    assert result.failure is not None
    assert result.failure.reason == "no frame was timed in 0.3 s: the game is held or stalled"


async def test_a_golden_image_is_recorded_and_noted_when_asked(
    probe_port: int, tmp_path: Path
) -> None:
    file = scenario(tmp_path, '[[steps]]\nscreenshot = "goldens/top.png"\nscreen = "top"\n')

    result = await run_one(probe_port, file, update_goldens=True)

    recorded = tmp_path / "goldens" / "top.png"
    assert result.passed
    assert result.notes == (f"recorded {recorded} (400x240)",)
    assert golden.read_png(recorded.read_bytes()).rgb == expected_top()
    assert (await run_one(probe_port, file)).notes == ()


async def test_a_scenario_needs_a_game_unless_it_launches_one(
    simulator_port: int, tmp_path: Path
) -> None:
    result = await run_one(simulator_port, scenario(tmp_path, '[[steps]]\nexpect = "a == 1"\n'))

    assert result.failure is not None
    assert result.failure.reason == "the console runs the agent, not a game: launch one first"
    assert result.failure.screenshot is None


async def test_a_launch_waits_for_the_game_and_its_steps_reach_it(
    simulator_port: int,
    probe_port: int,
    simulator_state: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    waited = consoles_come_back(monkeypatch, simulator_port, probe_port)
    file = scenario(
        tmp_path,
        f'[[steps]]\nlaunch = "{GAME:016X}"\npaused = true\n\n'
        '[[steps]]\nexpect = "busy == false"\n',
    )

    result = await run_one(simulator_port, file)

    assert result.failure is None
    assert waited == [(Role.PROBE, GAME)]
    assert (simulator_state / "events.log").read_text().splitlines() == [
        f"launch {GAME:016x} paused"
    ]


async def test_a_launch_stops_the_game_that_runs_first(
    simulator_port: int,
    probe_port: int,
    probe_process: subprocess.Popen[str],
    simulator_state: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    waited = consoles_come_back(monkeypatch, simulator_port, probe_port, leaving=probe_process)
    file = scenario(tmp_path, f'[[steps]]\nlaunch = "{GAME:016X}"\n')

    await run_one(probe_port, file)

    assert probe_process.returncode == 0
    assert waited == [(Role.AGENT, None), (Role.PROBE, GAME)]
    assert (simulator_state / "events.log").read_text().splitlines() == [
        "stop",
        f"launch {GAME:016x}",
    ]


async def test_a_launch_waits_for_the_agent_when_nothing_answers(
    simulator_port: int,
    probe_port: int,
    simulator_state: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    waited = consoles_come_back(monkeypatch, simulator_port, probe_port)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    nobody = closed.getsockname()[1]
    closed.close()
    file = scenario(tmp_path, f'[[steps]]\nlaunch = "{GAME:016X}"\n')

    result = await run_one(nobody, file)

    assert result.failure is None
    assert waited == [(Role.AGENT, None), (Role.PROBE, GAME)]
    assert (simulator_state / "events.log").read_text().splitlines() == [f"launch {GAME:016x}"]


def test_rc3ds_test_runs_a_directory_and_fails_when_one_scenario_does(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    scenario(folder, '[[steps]]\nexpect = "speed == 1.5"\n', "a-holds")
    scenario(folder, 'name = "too fast"\n[[steps]]\nexpect = "speed > 2"\n', "b-fails")
    results = tmp_path / "out"

    report = results / "junit.xml"

    code = cli.main(
        [
            "--host",
            f"127.0.0.1:{probe_port}",
            "test",
            str(folder),
            "--artifacts",
            str(results),
            "--junit",
            str(report),
        ]
    )

    assert code == 1
    output = capsys.readouterr()
    lines = output.out.splitlines()
    assert lines[0].startswith(f"PASS  a-holds ({folder / 'a-holds.toml'}), ")
    assert lines[1].startswith(f"FAIL  too fast ({folder / 'b-fails.toml'}), ")
    assert lines[2].startswith("      step 1, expect speed > 2: at frame ")
    assert f"      screenshot {results / 'b-fails.failure.png'}" in lines
    assert "      last output:" in lines
    assert lines[-1].startswith("2 scenarios: 1 passed, 1 failed in ")
    assert output.err == "rc3ds: 1 of 2 scenarios failed\n"
    suite = ElementTree.parse(report).getroot()
    assert (suite.get("tests"), suite.get("failures")) == ("2", "1")
    assert [case.get("name") for case in suite.iter("testcase")] == ["a-holds", "too fast"]


def test_rc3ds_test_passes_when_every_scenario_does(
    probe_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    file = scenario(tmp_path, '[[steps]]\nexpect = "speed == 1.5"\n')

    assert cli.main(["--host", f"127.0.0.1:{probe_port}", "test", str(file)]) == 0

    assert capsys.readouterr().out.splitlines()[-1].startswith("1 scenario: 1 passed, 0 failed")
    assert sorted(tmp_path.iterdir()) == [file]


@pytest.mark.parametrize(
    ("make", "complaint"),
    [
        (lambda folder: folder / "nowhere.toml", "nowhere.toml: no such file or directory"),
        (lambda folder: folder, "holds no .toml scenario"),
        (
            lambda folder: scenario(folder, "[[steps]]\nlaunch = 5\n"),
            "title.toml: step 1 (launch): launch is not a text",
        ),
    ],
)
def test_rc3ds_test_refuses_scenarios_it_cannot_read_before_reaching_the_console(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    make: object,
    complaint: str,
) -> None:
    path = make(tmp_path)  # type: ignore[operator]

    assert cli.main(["--host", "127.0.0.1:9", "test", str(path)]) == 1

    assert complaint in capsys.readouterr().err
