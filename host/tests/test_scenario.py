from pathlib import Path

import pytest

from rc3ds import golden, metrics, state
from rc3ds.golden import Allowance, Expectation, Region
from rc3ds.input import parse_steps
from rc3ds.scenario import (
    WAIT_TIMEOUT,
    Expect,
    Input,
    Launch,
    Log,
    Metrics,
    Pause,
    Resume,
    Scenario,
    ScenarioError,
    Screenshot,
    Step,
    Stop,
    Until,
    Wait,
    load,
    load_all,
    parse,
)

FILE = Path("scenarios/title.toml")
EVERY_ACTION = """
name = "A starts the game"

[[steps]]
launch = "000400000F3D5B00"
paused = true

[[steps]]
input = ["a:3", "wait", "touch=160,120"]

[[steps]]
step = 70

[[steps]]
pause = true

[[steps]]
resume = true

[[steps]]
wait = 1.5

[[steps]]
until = "frames >= 200"
timeout = 4

[[steps]]
expect = ['scene == "playing"', "a_presses == 1"]

[[steps]]
screenshot = "goldens/playing.png"
screen = "top"
tolerance = 8
max_different = "0.5%"
ignore = ["0,80,400,8", "0,0,10,10"]

[[steps]]
log = "second 2"

[[steps]]
metrics = ["frame.p95<=16.8ms", "late==0"]
seconds = 3

[[steps]]
stop = true
"""


def one_step(body: str) -> str:
    return f"[[steps]]\n{body}\n"


def test_every_action_reads_with_its_options() -> None:
    scenario = parse(EVERY_ACTION, FILE)

    assert scenario == Scenario(
        "A starts the game",
        FILE,
        (
            Launch(0x000400000F3D5B00, paused=True),
            Input(tuple(parse_steps(["a:3", "wait", "touch=160,120"]))),
            Step(70),
            Pause(),
            Resume(),
            Wait(1.5),
            Until(state.parse_condition("frames >= 200"), 4.0),
            Expect(
                (
                    state.parse_condition('scene == "playing"'),
                    state.parse_condition("a_presses == 1"),
                )
            ),
            Screenshot(
                Expectation(
                    Path("scenarios/goldens/playing.png"),
                    8,
                    Allowance(percent=0.5),
                    (Region(0, 80, 400, 8), Region(0, 0, 10, 10)),
                ),
                "top",
            ),
            Log("second 2", WAIT_TIMEOUT),
            Metrics(
                (metrics.parse_budget("frame.p95<=16.8ms"), metrics.parse_budget("late==0")), 3
            ),
            Stop(),
        ),
    )


def test_each_step_describes_itself_for_a_report() -> None:
    described = [str(step) for step in parse(EVERY_ACTION, FILE).steps]

    assert described == [
        "launch 000400000F3D5B00 paused",
        "input 3 steps, 5 frames",
        "step 70",
        "pause",
        "resume",
        "wait 1.5 s",
        "until frames >= 200",
        'expect scene == "playing", a_presses == 1',
        "screenshot playing.png",
        "log 'second 2'",
        "metrics frame.p95<=16.8ms, late==0",
        "stop",
    ]


def test_defaults_fill_what_a_step_leaves_out() -> None:
    text = "\n".join(
        one_step(body)
        for body in (
            'launch = "000400000f3d5b00"',
            'input = "a"',
            'expect = "busy == false"',
            'screenshot = "title.png"\nmax_different = 25',
            'until = "frames > 1"',
            'metrics = "late==0"',
        )
    )

    scenario = parse(text, FILE)

    assert scenario.name == "title"
    assert scenario.steps[0] == Launch(0x000400000F3D5B00, paused=False)
    assert scenario.steps[1] == Input(tuple(parse_steps(["a"])))
    assert scenario.steps[2] == Expect((state.parse_condition("busy == false"),))
    assert scenario.steps[3] == Screenshot(
        Expectation(Path("scenarios/title.png"), 0, Allowance(count=25)), "both"
    )
    assert scenario.steps[4] == Until(state.parse_condition("frames > 1"), WAIT_TIMEOUT)
    assert scenario.steps[5] == Metrics((metrics.parse_budget("late==0"),), 2.0)


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("steps = [", "title.toml: is not TOML"),
        ('name = "x"', "title.toml: has no \\[\\[steps\\]\\]"),
        ("steps = []", "has no \\[\\[steps\\]\\]"),
        ('title = "x"\n' + one_step("pause = true"), "has title; a scenario holds name and steps"),
        ("name = 3\n" + one_step("pause = true"), "name is not a text"),
        (one_step("paused = true"), "step 1: holds no action; a step holds one of launch, input"),
        (one_step("pause = true\nresume = true"), "step 1: holds pause, resume; a step holds"),
        (one_step("pause = true") + one_step("step = 0"), "step 2 \\(step\\): step is not a whole"),
        (one_step("step = 1.5"), "step is not a whole number from 1 to 4294967294"),
        (one_step("step = true"), "step is not a whole number"),
        (one_step("pause = false"), "\\(pause\\): write pause = true"),
        (one_step("stop = 1"), "write stop = true"),
        (one_step("step = 3\ntimeout = 2"), "\\(step\\): has timeout; it takes no options"),
        (one_step('until = "x > 1"\npaused = true'), "has paused; its options are timeout"),
        (one_step('launch = "4000000F3D5B00"'), "is not a title id of 16 hexadecimal digits"),
        (one_step('launch = "000400000F3D5BXX"'), "is not a title id of 16 hexadecimal digits"),
        (one_step('launch = "-00400000F3D5B00"'), "is not a title id of 16 hexadecimal digits"),
        (one_step('launch = "+00400000F3D5B00"'), "is not a title id of 16 hexadecimal digits"),
        (one_step('launch = "0004_0000F3D5B00"'), "is not a title id of 16 hexadecimal digits"),
        (one_step("launch = 5"), "launch is not a text"),
        (one_step('launch = "000400000F3D5B00"\npaused = "yes"'), "paused is not true or false"),
        (one_step('input = ["jump"]'), "\\(input\\): "),
        (one_step("input = []"), "input holds 1 to 512 steps, not 0"),
        (one_step("input = [1]"), "input is not a text or a list of texts"),
        (one_step("wait = 0"), "wait must be over 0 and at most 600 seconds"),
        (one_step('wait = "2s"'), "wait is not a number of seconds"),
        (one_step('until = "frames"'), "\\(until\\): 'frames' is not NAME OP VALUE"),
        (one_step('until = "frames > 1"\ntimeout = 601'), "timeout must be over 0"),
        (one_step("expect = []"), "expect holds no condition"),
        (one_step('expect = ["scene < \\"b\\""]'), "orders text"),
        (one_step('screenshot = "a.png"\nscreen = "left"'), "screen is one of both, top, bottom"),
        (one_step('screenshot = "a.png"\ntolerance = 256'), "tolerance is not a whole number"),
        (one_step('screenshot = "a.png"\nmax_different = "lots"'), "not a number of pixels"),
        (one_step('screenshot = "a.png"\nmax_different = 1.5'), "max_different is not a text"),
        (one_step('screenshot = "a.png"\nignore = ["1,2,3"]'), "is not X,Y,WIDTH,HEIGHT"),
        (one_step('log = ""'), "log is empty"),
        (one_step('metrics = ["fps>=60"]'), "'fps' is not one of"),
        (one_step("metrics = []"), "metrics holds no budget"),
        (one_step('metrics = "late==0"\nseconds = -1'), "seconds must be over 0"),
    ],
)
def test_what_cannot_be_run_is_refused_with_where_it_is(text: str, complaint: str) -> None:
    with pytest.raises(ScenarioError, match=complaint):
        parse(text, FILE)


def test_a_file_is_read_as_utf_8(tmp_path: Path) -> None:
    file = tmp_path / "title.toml"
    file.write_text(one_step('log = "niveau terminé"'), encoding="utf-8")

    assert load(file).steps == (Log("niveau terminé"),)


@pytest.mark.parametrize("content", [None, b"\xff\xfe"])
def test_a_file_that_cannot_be_read_is_refused(tmp_path: Path, content: bytes | None) -> None:
    file = tmp_path / "title.toml"
    if content is not None:
        file.write_bytes(content)

    with pytest.raises(ScenarioError, match=r"title\.toml: cannot be read"):
        load(file)


def test_a_golden_image_is_found_beside_the_scenario() -> None:
    step = parse(one_step('screenshot = "../goldens/a.png"'), Path("/x/scenarios/a.toml")).steps[0]

    assert isinstance(step, Screenshot)
    assert step.expectation.golden == Path("/x/scenarios/../goldens/a.png")
    assert golden.side_files(step.expectation.golden)[0].name == "a.actual.png"


def test_a_directory_gives_every_scenario_under_it_in_name_order(tmp_path: Path) -> None:
    for name in ("b.toml", "a.toml", "deeper/c.toml", "notes.txt"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(one_step("pause = true"))
    single = tmp_path / "deeper" / "c.toml"

    scenarios = load_all([tmp_path, single])

    assert [scenario.path.relative_to(tmp_path) for scenario in scenarios] == [
        Path("a.toml"),
        Path("b.toml"),
        Path("deeper/c.toml"),
        Path("deeper/c.toml"),
    ]


@pytest.mark.parametrize(
    ("name", "complaint"),
    [("nowhere.toml", "no such file or directory"), ("empty", "holds no .toml scenario")],
)
def test_paths_without_scenarios_are_refused(tmp_path: Path, name: str, complaint: str) -> None:
    (tmp_path / "empty").mkdir()

    with pytest.raises(ScenarioError, match=f"{name}: {complaint}"):
        load_all([tmp_path / name])
