import xml.etree.ElementTree as ElementTree
from pathlib import Path

from rc3ds import junit
from rc3ds.runner import Failure, Result
from rc3ds.scenario import Pause, Scenario

TITLE = Scenario("A starts the game", Path("scenarios/title.toml"), (Pause(),))
PAUSE = Scenario("pause holds", Path("scenarios/pause.toml"), (Pause(),))
FAILED = Failure(
    step=2,
    action="expect a_presses == 2",
    reason="a_presses == 2 does not hold: a_presses is 1",
    crash="data abort\nfault address 0x00000000",
    log="tick 1\nbell \x07 and nul \x00",
    screenshot=Path("rc3ds-results/pause.failure.png"),
)


def parsed(results: list[Result], seconds: float = 4.25) -> ElementTree.Element:
    return ElementTree.fromstring(junit.document(results, seconds))


def test_the_suite_counts_the_scenarios_and_their_failures() -> None:
    root = parsed([Result(TITLE, 1.5), Result(PAUSE, 2.75, FAILED)])

    assert root.tag == "testsuites"
    assert (root.get("tests"), root.get("failures"), root.get("time")) == ("2", "1", "4.250")
    suite = root.find("testsuite")
    assert suite is not None
    assert (suite.get("name"), suite.get("tests"), suite.get("failures")) == ("rc3ds", "2", "1")


def test_a_scenario_that_passed_is_a_bare_test_case() -> None:
    case = parsed([Result(TITLE, 1.5)]).find("testsuite/testcase")

    assert case is not None
    assert case.attrib == {
        "name": "A starts the game",
        "classname": "title",
        "file": "scenarios/title.toml",
        "time": "1.500",
    }
    assert list(case) == []


def test_a_failure_carries_the_step_the_crash_the_screenshot_and_the_output() -> None:
    case = parsed([Result(PAUSE, 2.75, FAILED)]).find("testsuite/testcase")

    assert case is not None
    failure = case.find("failure")
    assert failure is not None
    assert failure.get("message") == (
        "step 2, expect a_presses == 2: a_presses == 2 does not hold: a_presses is 1"
    )
    assert failure.text == (
        "the game crashed:\ndata abort\nfault address 0x00000000\n\n"
        "screenshot rc3ds-results/pause.failure.png"
    )
    assert case.findtext("system-out") == "tick 1\nbell ? and nul ?"


def test_what_a_run_recorded_goes_to_its_output() -> None:
    noted = Result(TITLE, 1.0, notes=("recorded scenarios/top.png (400x240)",))

    case = parsed([noted]).find("testsuite/testcase")

    assert case is not None
    assert case.findtext("system-out") == "recorded scenarios/top.png (400x240)"


def test_the_report_is_written_as_utf_8_with_its_declaration(tmp_path: Path) -> None:
    file = tmp_path / "reports" / "rc3ds.xml"

    junit.write(file, [Result(Scenario("niveau terminé", TITLE.path, ()), 0.5)], 0.5)

    text = file.read_text(encoding="utf-8")
    assert text.startswith("<?xml version='1.0' encoding='utf-8'?>\n<testsuites")
    assert 'name="niveau terminé"' in text
