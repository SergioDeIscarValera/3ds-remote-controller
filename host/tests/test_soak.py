import io
import json
from collections.abc import Awaitable, Callable

import pytest

from rc3ds import soak, target
from rc3ds.soak import STEPS, Cycle, Soak, SoakError, percentile, report, summarize
from tests.test_cia import TITLE_ID, build_cia

CONSOLE = target.Target("192.168.1.64", 33300)


def test_percentile_takes_the_nearest_rank() -> None:
    values = [float(value) for value in range(1, 21)]

    assert percentile(values, 0.5) == 10.0
    assert percentile(values, 0.95) == 19.0
    assert percentile([3.0], 0.95) == 3.0


def test_the_summary_skips_steps_a_failed_cycle_never_reached() -> None:
    cycles = [
        Cycle(1, "crash", dict.fromkeys(STEPS, 1.0)),
        Cycle(2, "stop", {"install": 3.0}, "launch", "SoakError: no game"),
    ]

    summaries = {summary.step: summary for summary in summarize(cycles)}

    assert summaries["install"].count == 2
    assert summaries["install"].longest == 3.0
    assert summaries["launch"].count == 1


def test_the_report_names_each_failure_and_its_step() -> None:
    cycles = [
        Cycle(1, "crash", dict.fromkeys(STEPS, 0.5)),
        Cycle(2, "stop", {"install": 6.0}, "launch", "TimeoutError: no reply"),
    ]

    lines = report(cycles, 120.0).splitlines()

    assert lines[0] == "2 cycles in 2.0 min: 1 passed, 1 failed"
    assert "| install | 2 | 0.50 s | 6.00 s | 6.00 s |" in lines
    assert lines[-1] == "| 2 | launch | TimeoutError: no reply |"


class FakeConsole:
    """Stands in for the steps of a Soak, recording the order they run in."""

    def __init__(self, failing: str | None = None) -> None:
        self.ran: list[str] = []
        self.failing = failing

    def step(self, name: str) -> Callable[..., Awaitable[None]]:
        async def run(*_: object) -> None:
            self.ran.append(name)
            if name == self.failing:
                raise SoakError(f"{name} broke | badly")

        return run


Faked = Callable[[str | None], tuple[Soak, FakeConsole]]


@pytest.fixture
def faked(monkeypatch: pytest.MonkeyPatch) -> Faked:
    def make(failing: str | None) -> tuple[Soak, FakeConsole]:
        fake = FakeConsole(failing)
        runner = Soak(CONSOLE, build_cia(TITLE_ID))
        for name in STEPS:
            monkeypatch.setattr(runner, f"_{name}", fake.step(name))
        monkeypatch.setattr(runner, "_recover", fake.step("recover"))
        return runner, fake

    return make


async def test_a_cycle_runs_every_step_in_order_and_times_each(faked: Faked) -> None:
    runner, fake = faked(None)

    cycle = await runner.run_cycle(2)

    assert fake.ran == list(STEPS)
    assert cycle.passed
    assert cycle.ending == "stop"
    assert list(cycle.seconds) == list(STEPS)


async def test_a_failed_step_ends_the_cycle_and_brings_the_console_back(faked: Faked) -> None:
    runner, fake = faked("screenshot")

    cycle = await runner.run_cycle(1)

    assert fake.ran == ["install", "launch", "input", "screenshot", "recover"]
    assert (cycle.ending, cycle.failed_step) == ("crash", "screenshot")
    assert cycle.failure == "SoakError: screenshot broke / badly"
    assert list(cycle.seconds) == ["install", "launch", "input"]


async def test_the_soak_logs_one_line_per_cycle_and_stops_at_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run_cycle(self: Soak, number: int) -> Cycle:
        return Cycle(number, "stop", {"install": 1.0})

    monkeypatch.setattr(Soak, "run_cycle", run_cycle)
    log = io.StringIO()

    done = await soak.soak(CONSOLE, build_cia(TITLE_ID), float("inf"), 3, log)

    assert [cycle.number for cycle in done] == [1, 2, 3]
    lines = [json.loads(line) for line in log.getvalue().splitlines()]
    assert lines[0] == {
        "number": 1,
        "ending": "stop",
        "seconds": {"install": 1.0},
        "failed_step": None,
        "failure": None,
        "passed": True,
    }
