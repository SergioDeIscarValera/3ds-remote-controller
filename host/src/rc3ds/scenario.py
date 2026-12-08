"""A scenario: one test of a game as a TOML file of steps that drive it and check it.

    name = "A starts the game"

    [[steps]]
    launch = "000400000F3D5B00"
    paused = true

    [[steps]]
    input = ["a:3"]

    [[steps]]
    step = 70

    [[steps]]
    expect = ['scene == "playing"', "a_presses == 1"]

    [[steps]]
    screenshot = "goldens/playing.png"
    screen = "top"

Each step holds one action and that action's options. Paths are relative to
the scenario file.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast, get_args

from rc3ds import golden, metrics, state
from rc3ds.input import MAX_STEPS, InputSyntaxError, describe_steps, parse_step
from rc3ds.probe import MOST_FRAMES_A_STEP
from rc3ds.protocol.messages import InputStep
from rc3ds.screenshot import Screen

WAIT_TIMEOUT = 10.0
"""Seconds an until or a log step waits by default."""
METRICS_SECONDS = 2.0
MOST_SECONDS = 600.0
_TITLE_ID = re.compile(r"[0-9A-Fa-f]{16}")


class ScenarioError(Exception):
    """A scenario file that cannot be read."""


@dataclass(frozen=True, slots=True)
class Launch:
    title_id: int
    paused: bool = False

    def __str__(self) -> str:
        return f"launch {self.title_id:016X}{' paused' if self.paused else ''}"


@dataclass(frozen=True, slots=True)
class Input:
    steps: tuple[InputStep, ...]

    def __str__(self) -> str:
        return f"input {describe_steps(self.steps)}"


@dataclass(frozen=True, slots=True)
class Step:
    frames: int

    def __str__(self) -> str:
        return f"step {self.frames}"


@dataclass(frozen=True, slots=True)
class Pause:
    def __str__(self) -> str:
        return "pause"


@dataclass(frozen=True, slots=True)
class Resume:
    def __str__(self) -> str:
        return "resume"


@dataclass(frozen=True, slots=True)
class Stop:
    def __str__(self) -> str:
        return "stop"


@dataclass(frozen=True, slots=True)
class Wait:
    seconds: float

    def __str__(self) -> str:
        return f"wait {self.seconds:g} s"


@dataclass(frozen=True, slots=True)
class Until:
    """Waits for a condition; a held game is stepped one frame at a time meanwhile."""

    condition: state.Condition
    timeout: float = WAIT_TIMEOUT

    def __str__(self) -> str:
        return f"until {self.condition}"


@dataclass(frozen=True, slots=True)
class Expect:
    conditions: tuple[state.Condition, ...]

    def __str__(self) -> str:
        return f"expect {', '.join(map(str, self.conditions))}"


@dataclass(frozen=True, slots=True)
class Screenshot:
    expectation: golden.Expectation
    screen: Screen = "both"

    def __str__(self) -> str:
        return f"screenshot {self.expectation.golden.name}"


@dataclass(frozen=True, slots=True)
class Log:
    """Waits for a text in the game's output; a held game is stepped meanwhile."""

    text: str
    timeout: float = WAIT_TIMEOUT

    def __str__(self) -> str:
        return f"log {self.text!r}"


@dataclass(frozen=True, slots=True)
class Metrics:
    budgets: tuple[metrics.Budget, ...]
    seconds: float = METRICS_SECONDS

    def __str__(self) -> str:
        return f"metrics {', '.join(budget.text for budget in self.budgets)}"


Action = (
    Launch
    | Input
    | Step
    | Pause
    | Resume
    | Stop
    | Wait
    | Until
    | Expect
    | Screenshot
    | Log
    | Metrics
)


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    path: Path
    steps: tuple[Action, ...]


def load(path: Path) -> Scenario:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ScenarioError(f"{path}: cannot be read: {error}") from None
    return parse(text, path)


def load_all(paths: Iterable[Path]) -> list[Scenario]:
    """Each file given, and every .toml file under each directory given, in name order."""
    return [load(file) for file in _files(paths)]


def _files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted(path.rglob("*.toml"))
            if not found:
                raise ScenarioError(f"{path}: holds no .toml scenario")
            files.extend(found)
        elif path.exists():
            files.append(path)
        else:
            raise ScenarioError(f"{path}: no such file or directory")
    return files


def parse(text: str, path: Path) -> Scenario:
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ScenarioError(f"{path}: is not TOML: {error}") from None
    unknown = set(document) - {"name", "steps"}
    if unknown:
        raise ScenarioError(f"{path}: has {_listed(unknown)}; a scenario holds name and steps")
    name = document.get("name", path.stem)
    if not isinstance(name, str) or not name.strip():
        raise ScenarioError(f"{path}: name is not a text")
    tables = document.get("steps")
    if not isinstance(tables, list) or not tables:
        raise ScenarioError(f"{path}: has no [[steps]]")
    steps = tuple(
        _step(table, path.parent, f"{path}: step {number}")
        for number, table in enumerate(tables, 1)
    )
    return Scenario(name, path, steps)


def _step(table: Mapping[str, object], base: Path, where: str) -> Action:
    actions = [key for key in table if key in _ACTIONS]
    if len(actions) != 1:
        raise ScenarioError(
            f"{where}: holds {_listed(actions) if actions else 'no action'}; "
            f"a step holds one of {', '.join(_ACTIONS)}"
        )
    action = actions[0]
    reader, options = _ACTIONS[action]
    unknown = set(table) - {action, *options}
    if unknown:
        allowed = f"its options are {', '.join(options)}" if options else "it takes no options"
        raise ScenarioError(f"{where} ({action}): has {_listed(unknown)}; {allowed}")
    try:
        return reader(_Fields(table, base))
    except (
        _FieldError,
        state.ConditionSyntaxError,
        InputSyntaxError,
        metrics.BudgetSyntaxError,
        golden.GoldenError,
    ) as error:
        raise ScenarioError(f"{where} ({action}): {error}") from None


class _FieldError(Exception):
    pass


class _Fields:
    """The values of one step, each read as the type its action needs."""

    def __init__(self, table: Mapping[str, object], base: Path) -> None:
        self._table = table
        self.base = base

    def has(self, key: str) -> bool:
        return key in self._table

    def text(self, key: str) -> str:
        value = self._table[key]
        if not isinstance(value, str):
            raise _FieldError(f"{key} is not a text")
        return value

    def texts(self, key: str) -> list[str]:
        value = self._table.get(key, [])
        if isinstance(value, str):
            return [value]
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise _FieldError(f"{key} is not a text or a list of texts")
        return list(value)

    def flag(self, key: str, default: bool = False) -> bool:
        value = self._table.get(key, default)
        if not isinstance(value, bool):
            raise _FieldError(f"{key} is not true or false")
        return value

    def number(self, key: str, smallest: int, largest: int, default: int = 0) -> int:
        value = self._table.get(key, default)
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not smallest <= value <= largest
        ):
            raise _FieldError(f"{key} is not a whole number from {smallest} to {largest}")
        return value

    def amount(self, key: str) -> str:
        """A count such as 25, or a share in a text such as "0.5%"."""
        value = self._table[key]
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        return self.text(key)

    def seconds(self, key: str, default: float | None = None) -> float:
        value = self._table.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise _FieldError(f"{key} is not a number of seconds")
        if not 0 < value <= MOST_SECONDS:
            raise _FieldError(f"{key} must be over 0 and at most {MOST_SECONDS:g} seconds")
        return float(value)

    def true(self, key: str) -> None:
        if self._table[key] is not True:
            raise _FieldError(f"write {key} = true")


def _launch(fields: _Fields) -> Launch:
    text = fields.text("launch")
    if _TITLE_ID.fullmatch(text) is None:
        raise _FieldError(f"{text!r} is not a title id of 16 hexadecimal digits")
    return Launch(int(text, 16), fields.flag("paused"))


def _input(fields: _Fields) -> Input:
    texts = fields.texts("input")
    if not 1 <= len(texts) <= MAX_STEPS:
        raise _FieldError(f"input holds 1 to {MAX_STEPS} steps, not {len(texts)}")
    return Input(tuple(parse_step(text) for text in texts))


def _frame_step(fields: _Fields) -> Step:
    return Step(fields.number("step", 1, MOST_FRAMES_A_STEP))


def _pause(fields: _Fields) -> Pause:
    fields.true("pause")
    return Pause()


def _resume(fields: _Fields) -> Resume:
    fields.true("resume")
    return Resume()


def _stop(fields: _Fields) -> Stop:
    fields.true("stop")
    return Stop()


def _wait(fields: _Fields) -> Wait:
    return Wait(fields.seconds("wait"))


def _until(fields: _Fields) -> Until:
    condition = state.parse_condition(fields.text("until"))
    return Until(condition, fields.seconds("timeout", WAIT_TIMEOUT))


def _expect(fields: _Fields) -> Expect:
    texts = fields.texts("expect")
    if not texts:
        raise _FieldError("expect holds no condition")
    return Expect(tuple(state.parse_condition(text) for text in texts))


def _screenshot(fields: _Fields) -> Screenshot:
    screen = fields.text("screen") if fields.has("screen") else "both"
    if screen not in get_args(Screen):
        raise _FieldError(f"screen is one of {', '.join(get_args(Screen))}, not {screen!r}")
    allowance = None
    if fields.has("max_different"):
        allowance = golden.parse_allowance(fields.amount("max_different"))
    expectation = golden.Expectation(
        fields.base / fields.text("screenshot"),
        fields.number("tolerance", 0, golden.MOST_CHANNEL_DIFFERENCE),
        allowance,
        tuple(golden.parse_region(text) for text in fields.texts("ignore")),
    )
    return Screenshot(expectation, cast(Screen, screen))


def _log(fields: _Fields) -> Log:
    text = fields.text("log")
    if not text:
        raise _FieldError("log is empty")
    return Log(text, fields.seconds("timeout", WAIT_TIMEOUT))


def _metrics(fields: _Fields) -> Metrics:
    texts = fields.texts("metrics")
    if not texts:
        raise _FieldError("metrics holds no budget")
    budgets = tuple(metrics.parse_budget(text) for text in texts)
    return Metrics(budgets, fields.seconds("seconds", METRICS_SECONDS))


_ACTIONS: dict[str, tuple[Callable[[_Fields], Action], tuple[str, ...]]] = {
    "launch": (_launch, ("paused",)),
    "input": (_input, ()),
    "step": (_frame_step, ()),
    "pause": (_pause, ()),
    "resume": (_resume, ()),
    "stop": (_stop, ()),
    "wait": (_wait, ()),
    "until": (_until, ("timeout",)),
    "expect": (_expect, ()),
    "screenshot": (_screenshot, ("screen", "tolerance", "max_different", "ignore")),
    "log": (_log, ("timeout",)),
    "metrics": (_metrics, ("seconds",)),
}


def _listed(keys: Iterable[str]) -> str:
    return ", ".join(sorted(keys))
