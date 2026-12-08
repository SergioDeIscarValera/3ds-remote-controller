"""Repeats the whole loop on a console for as long as asked and records how each step went.

Each cycle installs the game, launches it, plays input, takes a screenshot and ends the game,
by stopping it on even cycles and crashing it on odd ones. A failed cycle is recorded with the
step it failed at, and the console is brought back to the agent before the next one.

    uv run python -m rc3ds.soak --host 192.168.1.64 --minutes 60 \\
        ../examples/probe-demo/rc3ds-probe-demo.cia --log soak.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TextIO

from rc3ds import cia, discovery, session, target
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.input import parse_steps
from rc3ds.pairing import PairingError
from rc3ds.probe import FrameStalledError, InputStalledError, Probe
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import CrashKind, Role

CLIENT_NAME = "rc3ds soak"
CRASH_POLL_SECONDS = 0.05
CRASH_WAIT_SECONDS = 5.0
STEPS = ("install", "launch", "input", "screenshot", "end", "return")


class SoakError(Exception):
    """A step finished, but not as the game should have."""


FAILURES = (
    SoakError,
    RemoteError,
    ConnectionLostError,
    ProtocolError,
    FrameStalledError,
    InputStalledError,
    PairingError,
    TimeoutError,
    OSError,
)
"""What a step may fail with on a console; anything else is a fault of the soak itself."""


@dataclass(slots=True)
class Cycle:
    number: int
    ending: str
    seconds: dict[str, float] = field(default_factory=dict)
    failed_step: str | None = None
    failure: str | None = None

    @property
    def passed(self) -> bool:
        return self.failed_step is None


@dataclass(frozen=True, slots=True)
class StepSummary:
    step: str
    count: int
    median: float
    p95: float
    longest: float


def percentile(values: Sequence[float], fraction: float) -> float:
    """The nearest-rank percentile: the smallest value at least fraction of them reach."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def summarize(cycles: Sequence[Cycle]) -> list[StepSummary]:
    summaries = []
    for step in STEPS:
        values = [cycle.seconds[step] for cycle in cycles if step in cycle.seconds]
        if values:
            summaries.append(
                StepSummary(
                    step,
                    len(values),
                    percentile(values, 0.5),
                    percentile(values, 0.95),
                    max(values),
                )
            )
    return summaries


def report(cycles: Sequence[Cycle], elapsed_seconds: float) -> str:
    """A Markdown summary: the cycles, the failures with their steps, and the step timings."""
    failed = [cycle for cycle in cycles if not cycle.passed]
    lines = [
        f"{len(cycles)} cycles in {elapsed_seconds / 60:.1f} min: "
        f"{len(cycles) - len(failed)} passed, {len(failed)} failed",
        "",
        "| Step | Count | Median | p95 | Longest |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {s.step} | {s.count} | {s.median:.2f} s | {s.p95:.2f} s | {s.longest:.2f} s |"
        for s in summarize(cycles)
    ]
    if failed:
        lines += ["", "| Cycle | Step | Failure |", "|---|---|---|"]
        lines += [f"| {c.number} | {c.failed_step} | {c.failure} |" for c in failed]
    return "\n".join(lines)


class Soak:
    def __init__(self, console: target.Target, game: bytes) -> None:
        self._address = console.address
        self._agent_port = console.port
        self._game = game
        self._title_id = cia.title_id(game)
        self._game_port = 0

    async def run_cycle(self, number: int) -> Cycle:
        cycle = Cycle(number, "crash" if number % 2 else "stop")
        steps = {
            "install": self._install,
            "launch": self._launch,
            "input": self._input,
            "screenshot": self._screenshot,
            "end": lambda: self._end(cycle.ending),
            "return": self._return,
        }
        for step in STEPS:
            started = time.monotonic()
            try:
                await steps[step]()
            except FAILURES as error:
                cycle.failed_step = step
                cycle.failure = f"{type(error).__name__}: {error}".replace("|", "/")
                await self._recover()
                return cycle
            cycle.seconds[step] = time.monotonic() - started
        return cycle

    async def _agent(self) -> Connection:
        return await session.connect(self._address, self._agent_port, CLIENT_NAME)

    async def _probe(self) -> Connection:
        return await session.connect(self._address, self._game_port, CLIENT_NAME)

    async def _install(self) -> None:
        async with await self._agent() as connection:
            await Agent(connection, client_name=CLIENT_NAME).install(
                self._game, title_id=self._title_id
            )

    async def _launch(self) -> None:
        async with await self._agent() as connection:
            await Agent(connection, client_name=CLIENT_NAME).launch(self._title_id)
        game = await discovery.wait_for(self._address, Role.PROBE, title_id=self._title_id)
        if game is None:
            raise SoakError(f"the game did not answer in {discovery.RETURN_TIMEOUT:g} s")
        self._game_port = game.port

    async def _input(self) -> None:
        async with await self._probe() as connection:
            probe = Probe(connection, client_name=CLIENT_NAME)
            await probe.wait_for_main_loop()
            await probe.play_input(parse_steps(["a"]))
            await probe.wait_for_input()

    async def _screenshot(self) -> None:
        async with await self._probe() as connection:
            shot = await Probe(connection, client_name=CLIENT_NAME).screenshot()
        if not shot.between_frames:
            raise SoakError("the screenshot was taken while a frame was being drawn")
        if len(set(shot.top.rgb)) < 2:
            raise SoakError("the top screen was blank")

    async def _end(self, ending: str) -> None:
        async with await self._probe() as connection:
            probe = Probe(connection, client_name=CLIENT_NAME)
            if ending == "crash":
                await probe.play_input(parse_steps(["select"]))
                await _crash_report(probe)
            await probe.stop()

    async def _return(self) -> None:
        if await discovery.wait_for(self._address, Role.AGENT) is None:
            raise SoakError(f"the agent did not answer in {discovery.RETURN_TIMEOUT:g} s")

    async def _recover(self) -> None:
        """Stops a game left running and waits for the agent, so the next cycle starts clean."""
        with contextlib.suppress(*FAILURES):
            async with await self._agent() as connection:
                if (await connection.hello(CLIENT_NAME)).role is Role.PROBE:
                    await Probe(connection, client_name=CLIENT_NAME).stop()
        await discovery.wait_for(self._address, Role.AGENT)


async def _crash_report(probe: Probe) -> None:
    deadline = time.monotonic() + CRASH_WAIT_SECONDS
    while time.monotonic() < deadline:
        found = await probe.crash_report()
        if found is not None:
            if found.kind is not CrashKind.DATA_ABORT:
                raise SoakError(f"the game crashed with {found.kind.name}, not a data abort")
            return
        await asyncio.sleep(CRASH_POLL_SECONDS)
    raise SoakError(f"no crash was reported {CRASH_WAIT_SECONDS:g} s after SELECT")


async def soak(
    console: target.Target, game: bytes, until: float, cycles: int | None, log: TextIO
) -> list[Cycle]:
    runner = Soak(console, game)
    done: list[Cycle] = []
    while time.monotonic() < until and (cycles is None or len(done) < cycles):
        cycle = await runner.run_cycle(len(done) + 1)
        done.append(cycle)
        log.write(json.dumps({**asdict(cycle), "passed": cycle.passed}) + "\n")
        log.flush()
        verdict = "ok" if cycle.passed else f"FAILED at {cycle.failed_step}: {cycle.failure}"
        print(f"cycle {cycle.number} ({cycle.ending}): {verdict}", file=sys.stderr, flush=True)
    return done


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rc3ds.soak", description=__doc__)
    parser.add_argument("game", type=Path, help="a CIA that links the probe, such as the demo")
    parser.add_argument("--host", help="the console, as for rc3ds")
    parser.add_argument("--minutes", type=float, default=60.0)
    parser.add_argument("--cycles", type=int, help="stop after this many cycles")
    parser.add_argument("--log", type=Path, default=Path("soak.jsonl"), help="one line per cycle")
    arguments = parser.parse_args(argv)

    async def run() -> list[Cycle]:
        console = await target.locate(arguments.host)
        started = time.monotonic()
        with arguments.log.open("w", encoding="utf-8") as log:
            done = await soak(
                console,
                arguments.game.read_bytes(),
                started + arguments.minutes * 60,
                arguments.cycles,
                log,
            )
        print(report(done, time.monotonic() - started))
        return done

    done = asyncio.run(run())
    return 0 if done and all(cycle.passed for cycle in done) else 1


if __name__ == "__main__":
    sys.exit(main())
