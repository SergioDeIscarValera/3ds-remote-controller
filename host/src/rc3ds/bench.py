"""Measures how fast the loop runs on a console and how much the game carries, so that a
change can be compared with the build before it.

    uv run python -m rc3ds.bench ../examples/probe-demo/rc3ds-probe-demo.cia \\
        --host 192.168.1.64 --runs 5 --out before.json
    uv run python -m rc3ds.bench --compare before.json after.json

With --edited, another build of the same game, it also measures what a change costs
without an install.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import subprocess
import sys
import time
from collections.abc import Awaitable, Sequence
from dataclasses import asdict, dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import TypeVar

from rc3ds import cia, discovery, recording, session, target
from rc3ds.agent import Agent
from rc3ds.connection import Connection
from rc3ds.input import parse_steps
from rc3ds.probe import Probe
from rc3ds.protocol.messages import Role
from rc3ds.reload import Reloader

CLIENT_NAME = "rc3ds bench"
TRANSFER_SIZE = 1024 * 1024
TRANSFER_PATH = "/3ds/rc3ds/bench.bin"
FRAME_WINDOW_SECONDS = 2.0
REWOUND_FRAMES = 60
DISCOVER_TIMEOUT = 5.0

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Measure:
    unit: str
    meaning: str


MEASURES: dict[str, Measure] = {
    "cli_import": Measure("ms", "a new Python process imports the command line"),
    "mcp_import": Measure("ms", "a new Python process imports the MCP server"),
    "discover": Measure("ms", "the console answers a discovery query sent to its address"),
    "connect": Measure("ms", "TCP connection, hello and session handshake with the agent"),
    "request": Measure("ms", "the smallest request, hello, and its reply over an open session"),
    "device_info": Measure("ms", "device info, which asks the console's services"),
    "push": Measure("ms", "write a 1 MiB file to the SD card"),
    "pull": Measure("ms", "read the 1 MiB file back"),
    "install": Measure("ms", "install the game's CIA over the last one"),
    "launch": Measure("ms", "from the launch request until the game's probe answers"),
    "probe_connect": Measure("ms", "TCP connection, hello and session handshake with the probe"),
    "screenshot": Measure("ms", "both screens, from the request to the decoded image"),
    "input": Measure("ms", "play A and wait until the game has read it"),
    "return": Measure("ms", "from the stop request until the agent answers again"),
    "game_heap_used": Measure("KiB", "heap the game and its probe hold"),
    "game_linear_free": Measure("KiB", "linear memory left to the game"),
    "game_frame": Measure("us", "the game's frame time, median over 2 s"),
    "game_cpu": Measure("us", "the game's main-thread time per frame, median over 2 s"),
    "reload": Measure("ms", "put an edited build into the running game"),
    "start_over": Measure("ms", "run the game from its beginning in the same process"),
    "record": Measure("ms", "start recording the game"),
    "rewind": Measure("ms", f"take the recorded game {REWOUND_FRAMES} frames back"),
    "recorded_frame": Measure("us", "the recorded game's frame time, median over 2 s"),
    "recorded_cpu": Measure("us", "its main-thread time per frame, median over 2 s"),
}


@dataclass(slots=True)
class Result:
    host_version: str
    agent_build: int
    runs: int
    samples: dict[str, list[float]] = field(default_factory=dict)

    def add(self, name: str, value: float) -> None:
        self.samples.setdefault(name, []).append(value)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> Result:
        data = json.loads(text)
        return cls(data["host_version"], data["agent_build"], data["runs"], data["samples"])


async def _timed(result: Result, name: str, operation: Awaitable[T]) -> T:
    started = time.perf_counter()
    value = await operation
    result.add(name, (time.perf_counter() - started) * 1000)
    return value


def import_milliseconds(module: str) -> float:
    """How long a fresh interpreter takes to import module, the start of every command."""
    started = time.perf_counter()
    subprocess.run([sys.executable, "-c", f"import {module}"], check=True)
    return (time.perf_counter() - started) * 1000


async def _connect(address: str, port: int) -> Connection:
    return await session.connect(address, port, CLIENT_NAME)


async def measure_agent(result: Result, address: str, port: int) -> None:
    """One run of what the agent does while no game runs."""
    found = await _timed(
        result,
        "discover",
        discovery.discover(
            DISCOVER_TIMEOUT, first_only=True, targets=(address,), port=port, listen_port=None
        ),
    )
    if not found:
        raise TimeoutError(f"no console answered at {address}:{port}")
    connection = await _timed(result, "connect", _connect(address, port))
    async with connection:
        agent = Agent(connection, client_name=CLIENT_NAME)
        await _timed(result, "request", agent.hello())
        await _timed(result, "device_info", agent.device_info())
        payload = bytes(range(256)) * (TRANSFER_SIZE // 256)
        await _timed(result, "push", agent.write_file(TRANSFER_PATH, payload))
        pulled = await _timed(result, "pull", agent.read_file(TRANSFER_PATH))
        await agent.delete_path(TRANSFER_PATH)
    if pulled != payload:
        raise ValueError("the file read back differs from the file written")


async def measure_game(
    result: Result, address: str, port: int, game: Path, edited: Path | None = None
) -> None:
    """One run of the loop with a game: install, launch, observe, drive and stop it."""
    package = game.read_bytes()
    title_id = cia.title_id(package)
    async with await _connect(address, port) as connection:
        agent = Agent(connection, client_name=CLIENT_NAME)
        await _timed(result, "install", agent.install(package, title_id=title_id))
        started = time.perf_counter()
        await agent.launch(title_id)
    console = await discovery.wait_for(address, Role.PROBE, title_id=title_id, port=port)
    if console is None:
        raise TimeoutError(f"the game did not answer in {discovery.RETURN_TIMEOUT:g} s")
    result.add("launch", (time.perf_counter() - started) * 1000)

    connection = await _timed(result, "probe_connect", _connect(address, console.port))
    async with connection:
        probe = Probe(connection, client_name=CLIENT_NAME)
        await probe.wait_for_main_loop()
        await _timed(result, "screenshot", probe.screenshot())
        await _timed(result, "input", _play_a(probe))
        memory = await probe.memory_status()
        result.add("game_heap_used", memory.heap_used / 1024)
        result.add("game_linear_free", memory.linear_free / 1024)
        await _measure_frames(result, probe, "game")
        if edited is not None:
            await measure_changes(result, probe, title_id, game.with_suffix(".elf"), edited)
        started = time.perf_counter()
        await probe.stop()
    if await discovery.wait_for(address, Role.AGENT, port=port) is None:
        raise TimeoutError(f"the agent did not answer in {discovery.RETURN_TIMEOUT:g} s")
    result.add("return", (time.perf_counter() - started) * 1000)


async def measure_changes(
    result: Result, probe: Probe, title_id: int, build: Path, edited: Path
) -> None:
    """One run of what replaces an install: change the running game, start it over, record
    it and take it back."""
    reloader = await Reloader.attach(probe, title_id, known=build)
    await _timed(result, "reload", reloader.load(edited))
    await _timed(result, "reload", reloader.load(build))
    await _timed(result, "start_over", reloader.start_over(build))
    await _timed(result, "record", recording.start(probe, title_id, known=build))
    await _measure_frames(result, probe, "recorded")
    await _timed(result, "rewind", recording.rewind(probe, frames=REWOUND_FRAMES))
    await probe.stop_recording()
    await probe.resume()


async def _measure_frames(result: Result, probe: Probe, whose: str) -> None:
    cursor = (await probe.read_metrics()).next
    await asyncio.sleep(FRAME_WINDOW_SECONDS)
    frames = [frame for frame in (await probe.read_metrics(cursor)).frames if not frame.held]
    if frames:
        result.add(f"{whose}_frame", statistics.median(frame.frame_us for frame in frames))
        result.add(f"{whose}_cpu", statistics.median(frame.cpu_us for frame in frames))


async def _play_a(probe: Probe) -> None:
    await probe.play_input(parse_steps(["a"]))
    await probe.wait_for_input()


async def bench(
    console: target.Target, game: Path, runs: int, edited: Path | None = None
) -> Result:
    async with await Connection.open(console.address, console.port) as connection:
        build = (await connection.hello(CLIENT_NAME)).build
    result = Result(version("rc3ds"), build, runs)
    for _ in range(runs):
        result.add("cli_import", import_milliseconds("rc3ds.cli"))
        result.add("mcp_import", import_milliseconds("rc3ds.mcp_server"))
        await measure_agent(result, console.address, console.port)
        await measure_game(result, console.address, console.port, game, edited)
    return result


def _median(values: Sequence[float]) -> float:
    return statistics.median(values) if values else float("nan")


def _number(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:.1f}"


def report(result: Result) -> str:
    lines = [
        f"rc3ds {result.host_version}, agent build {result.agent_build}, {result.runs} runs",
        "",
        "| Measure | Unit | Median | Fastest | Slowest | What |",
        "|---|---|---|---|---|---|",
    ]
    for name, measure in MEASURES.items():
        values = result.samples.get(name, [])
        if not values:
            continue
        lines.append(
            f"| {name} | {measure.unit} | {_number(_median(values))} | {_number(min(values))} "
            f"| {_number(max(values))} | {measure.meaning} |"
        )
    return "\n".join(lines)


def compare(before: Result, after: Result) -> str:
    lines = [
        f"Before: rc3ds {before.host_version}, agent build {before.agent_build}, "
        f"{before.runs} runs. After: rc3ds {after.host_version}, agent build "
        f"{after.agent_build}, {after.runs} runs. Medians.",
        "",
        "| Measure | Unit | Before | After | Change |",
        "|---|---|---|---|---|",
    ]
    for name, measure in MEASURES.items():
        old, new = before.samples.get(name), after.samples.get(name)
        if not old or not new:
            continue
        was, now = _median(old), _median(new)
        change = f"{(now - was) / was * 100:+.0f}%" if was else "n/a"
        lines.append(f"| {name} | {measure.unit} | {_number(was)} | {_number(now)} | {change} |")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rc3ds.bench", description=__doc__)
    parser.add_argument("game", type=Path, nargs="?", help="a CIA that links the probe")
    parser.add_argument(
        "--edited", type=Path, help="the ELF of another build of it, to change it while it runs"
    )
    parser.add_argument("--host", help="the console, as for rc3ds")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--out", type=Path, help="where to keep every sample as JSON")
    parser.add_argument(
        "--compare", type=Path, nargs=2, metavar=("BEFORE", "AFTER"), help="compare two results"
    )
    arguments = parser.parse_args(argv)

    if arguments.compare:
        before, after = (Result.from_json(path.read_text()) for path in arguments.compare)
        print(compare(before, after))
        return 0
    if arguments.game is None:
        parser.error("a game is needed to measure, or --compare with two results")

    async def run() -> Result:
        console = await target.locate(arguments.host)
        return await bench(console, arguments.game, arguments.runs, arguments.edited)

    result = asyncio.run(run())
    if arguments.out:
        arguments.out.write_text(result.to_json(), encoding="utf-8")
    print(report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
