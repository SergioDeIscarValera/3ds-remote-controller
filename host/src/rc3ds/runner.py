"""Runs scenarios on a console: each step in turn, until the first that fails."""

from __future__ import annotations

import asyncio
import codecs
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from rc3ds import crash, discovery, golden, metrics, screens, session, state
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.dwarf import DwarfError
from rc3ds.image import ImageError
from rc3ds.probe import FrameStalledError, InputStalledError, Probe
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import Role
from rc3ds.relink import RelinkError
from rc3ds.reload import Reloader, ReloadError
from rc3ds.scenario import (
    Action,
    Expect,
    Input,
    Launch,
    Log,
    Metrics,
    Pause,
    Resume,
    Scenario,
    Screenshot,
    Step,
    Stop,
    Until,
    Wait,
)
from rc3ds.target import TargetError

CLIENT_NAME = "rc3ds test"
POLL_SECONDS = 0.05
LOG_LINES = 20
_BEYOND_THE_LAST = 0xFFFFFFFF


class StepFailedError(Exception):
    """A step whose check did not hold."""


_STEP_ERRORS = (
    StepFailedError,
    RemoteError,
    ConnectionLostError,
    ProtocolError,
    TargetError,
    FrameStalledError,
    InputStalledError,
    golden.GoldenError,
    state.StateError,
    TimeoutError,
    OSError,
)


@dataclass(frozen=True, slots=True)
class Failure:
    step: int
    """1 for the first step."""
    action: str
    reason: str
    crash: str | None = None
    log: str = ""
    """The last lines the game wrote."""
    screenshot: Path | None = None


@dataclass(frozen=True, slots=True)
class Result:
    scenario: Scenario
    seconds: float
    failure: Failure | None = None
    notes: tuple[str, ...] = ()
    """What the run changed, such as a golden image it recorded."""

    @property
    def passed(self) -> bool:
        return self.failure is None


@dataclass
class _Run:
    """What one scenario's steps share: the connection to the console and the game's output."""

    address: str
    port: int
    connection: Connection | None = None
    game: Probe | None = None
    looping: bool = False
    """Whether the game has reached its main loop, where its watched values are copied."""
    log: bytearray = field(default_factory=bytearray)
    log_cursor: int = 0
    notes: list[str] = field(default_factory=list)

    async def connect(self) -> Connection:
        if self.connection is None:
            self.connection = await session.connect(self.address, self.port, CLIENT_NAME)
        return self.connection

    async def disconnect(self) -> None:
        self.game = None
        if self.connection is not None:
            await self.connection.close()
            self.connection = None

    async def probe(self, *, in_main_loop: bool = True) -> Probe:
        if self.game is None:
            connection = await self.connect()
            hello = await connection.hello(CLIENT_NAME)
            if hello.role is not Role.PROBE:
                raise TargetError("the console runs the agent, not a game: launch one first")
            self.game = Probe(connection)
        if in_main_loop and not self.looping:
            await self.game.wait_for_main_loop()
            self.looping = True
        return self.game

    async def wait_for(self, role: Role, title_id: int | None = None) -> None:
        await self.disconnect()
        console = await discovery.wait_for(self.address, role, title_id=title_id)
        if console is None:
            raise TimeoutError(f"no {role.name.lower()} answered in {discovery.RETURN_TIMEOUT:g} s")
        self.port = console.port

    async def read_log(self, probe: Probe) -> None:
        while chunk := (await probe.read_log(self.log_cursor)).text:
            self.log += chunk
            self.log_cursor += len(chunk)

    def log_tail(self) -> str:
        text = codecs.decode(bytes(self.log), "utf-8", errors="replace")
        return "\n".join(text.splitlines()[-LOG_LINES:])


class Runner:
    """Runs scenarios one after another.

    With in_place, a game that runs already starts over in its process where a scenario
    launches it, which takes a fraction of the time. It is launched all the same when it
    cannot, as when it was built without probe.mk's flags for that.
    """

    def __init__(
        self,
        address: str,
        port: int,
        artifacts: Path,
        *,
        update_goldens: bool = False,
        in_place: bool = False,
    ) -> None:
        self._address = address
        self._port = port
        self._artifacts = artifacts
        self._update_goldens = update_goldens
        self._in_place = in_place

    async def run(self, scenario: Scenario) -> Result:
        started = time.monotonic()
        run = _Run(self._address, self._port)
        failure = None
        try:
            for number, action in enumerate(scenario.steps, 1):
                try:
                    await self._perform(action, run)
                except _STEP_ERRORS as error:
                    reason = str(error) or type(error).__name__
                    failure = await self._failure(scenario, number, action, reason, run)
                    break
        finally:
            await run.disconnect()
        return Result(scenario, time.monotonic() - started, failure, tuple(run.notes))

    async def _perform(self, action: Action, run: _Run) -> None:
        match action:
            case Launch(title_id, paused):
                if not (self._in_place and await _start_over(run, title_id, paused)):
                    await _launch(run, title_id, paused)
            case Stop():
                await (await run.probe()).stop()
                await run.wait_for(Role.AGENT)
            case Input(steps):
                probe = await run.probe()
                await probe.play_input(steps)
                if await probe.runs_freely():
                    await probe.wait_for_input()
            case Step(frames):
                await (await run.probe()).step(frames)
            case Pause():
                await (await run.probe()).pause()
            case Resume():
                await (await run.probe()).resume()
            case Wait(seconds):
                await asyncio.sleep(seconds)
            case Until(condition, timeout):
                await _until(run, timeout, lambda probe: _condition_holds(probe, condition))
            case Expect(conditions):
                await _expect(await run.probe(), conditions)
            case Log(text, timeout):
                await _until(run, timeout, lambda probe: _logged(run, probe, text))
            case Metrics(budgets, seconds):
                await _metrics(await run.probe(), budgets, seconds)
            case Screenshot(expectation, screen):
                shot = await (await run.probe()).screenshot()
                told = golden.check(shot.image(screen), expectation, update=self._update_goldens)
                if not told.startswith("matches"):
                    run.notes.append(told)

    async def _failure(
        self, scenario: Scenario, number: int, action: Action, reason: str, run: _Run
    ) -> Failure:
        """The failed step, with what the game can still tell about it."""
        report, shown = None, None
        try:
            await run.disconnect()
            probe = await run.probe(in_main_loop=False)
            found = await probe.crash_report()
            report = None if found is None else crash.describe(found)
            await run.read_log(probe)
            shown = self._artifacts / f"{scenario.path.stem}.failure.png"
            shown.parent.mkdir(parents=True, exist_ok=True)
            shown.write_bytes(screens.png((await probe.screenshot()).image("both")))
        except _STEP_ERRORS:
            pass
        return Failure(number, str(action), reason, report, run.log_tail(), shown)


async def _start_over(run: _Run, title_id: int, paused: bool) -> bool:
    """Whether the game runs already and could start over."""
    try:
        connection = await run.connect()
        hello = await connection.hello(CLIENT_NAME)
        if hello.role is not Role.PROBE or hello.title_id != title_id:
            return False
        probe = Probe(connection)
        reloader = await Reloader.attach(probe, title_id)
        await run.read_log(probe)
        run.log.clear()
        await reloader.start_over(paused=paused)
    except (ReloadError, RelinkError, DwarfError, ImageError, RemoteError) as error:
        run.notes.append(f"launched, since the game cannot start over in place: {error}")
        return False
    except OSError:
        return False
    run.looping = False
    await run.probe()
    return True


async def _launch(run: _Run, title_id: int, paused: bool) -> None:
    """Stops the game that runs first; waits for the agent when the console is between the two."""
    try:
        connection = await run.connect()
    except OSError:
        await run.wait_for(Role.AGENT)
        connection = await run.connect()
    if (await connection.hello(CLIENT_NAME)).role is Role.PROBE:
        await Probe(connection).stop()
        await run.wait_for(Role.AGENT)
        connection = await run.connect()
    await Agent(connection).launch(title_id, paused=paused)
    await run.wait_for(Role.PROBE, title_id)
    run.looping = False
    run.log.clear()
    run.log_cursor = 0
    await run.probe()


async def _until(
    run: _Run, timeout: float, holds: Callable[[Probe], Awaitable[str | None]]
) -> None:
    """Checks until holds gives None, stepping a held game one frame at a time meanwhile;
    a crash ends the wait."""
    deadline = time.monotonic() + timeout
    while True:
        probe = await run.probe()
        reason = await holds(probe)
        if reason is None:
            return
        if await probe.crash_report() is not None:
            raise StepFailedError(f"the game crashed while {reason}")
        if time.monotonic() >= deadline:
            raise StepFailedError(f"after {timeout:g} s, {reason}")
        if await probe.runs_freely():
            await asyncio.sleep(POLL_SECONDS)
        else:
            await probe.step(1)


async def _condition_holds(probe: Probe, condition: state.Condition) -> str | None:
    try:
        return condition.check(state.read(await probe.read_state()))
    except state.StateError as error:
        return str(error)


async def _logged(run: _Run, probe: Probe, text: str) -> str | None:
    await run.read_log(probe)
    if text.encode() in run.log:
        return None
    return f"{text!r} is not in the game's output"


async def _expect(probe: Probe, conditions: tuple[state.Condition, ...]) -> None:
    watched = state.read(await probe.read_state())
    reasons = [reason for condition in conditions if (reason := condition.check(watched))]
    if reasons:
        raise StepFailedError(f"at frame {watched.frame}, " + "; ".join(reasons))


async def _metrics(probe: Probe, budgets: tuple[metrics.Budget, ...], seconds: float) -> None:
    cursor = (await probe.read_metrics(cursor=_BEYOND_THE_LAST)).next
    await asyncio.sleep(seconds)
    timed = await probe.read_metrics(cursor)
    summary = metrics.summarize(timed.start, timed.frames)
    if summary is None:
        raise StepFailedError(f"no frame was timed in {seconds:g} s: the game is held or stalled")
    report, failed = metrics.describe_budgets(budgets, summary, await probe.memory_status())
    if failed:
        missed = [
            line.removeprefix("FAIL").strip()
            for line in report.splitlines()
            if line.startswith("FAIL")
        ]
        raise StepFailedError(f"{failed} of {len(budgets)} budgets failed: " + "; ".join(missed))


def describe(result: Result) -> str:
    """One line for a scenario that passed; for one that failed, why, and what the game showed."""
    verdict = "PASS" if result.passed else "FAIL"
    lines = [f"{verdict}  {result.scenario.name} ({result.scenario.path}), {result.seconds:.1f} s"]
    lines.extend(f"      {note}" for note in result.notes)
    failure = result.failure
    if failure is None:
        return "\n".join(lines)
    lines.append(f"      step {failure.step}, {failure.action}: {failure.reason}")
    if failure.crash is not None:
        lines.append("      the game crashed:")
        lines.extend(f"        {line}".rstrip() for line in failure.crash.splitlines())
    if failure.screenshot is not None:
        lines.append(f"      screenshot {failure.screenshot}")
    if failure.log:
        lines.append("      last output:")
        lines.extend(f"        {line}" for line in failure.log.splitlines())
    return "\n".join(lines)


def summarize(results: list[Result], seconds: float) -> str:
    failed = sum(not result.passed for result in results)
    plural = "scenario" if len(results) == 1 else "scenarios"
    return (
        f"{len(results)} {plural}: {len(results) - failed} passed, {failed} failed "
        f"in {seconds:.1f} s"
    )
