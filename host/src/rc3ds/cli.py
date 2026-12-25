from __future__ import annotations

import argparse
import asyncio
import codecs
import math
import os
import posixpath
import signal
import socket
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import get_args

from rc3ds import (
    blame,
    bootstrap,
    burst,
    cia,
    crash,
    debugger,
    deploy,
    discovery,
    film,
    gdb_server,
    golden,
    junit,
    metrics,
    movie,
    pairing,
    profile_report,
    profiler,
    program,
    recording,
    reload,
    runner,
    running_code,
    scenario,
    screens,
    session,
    state,
    symbols,
    target,
    usage,
)
from rc3ds.agent import Agent
from rc3ds.builds import keep_build
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.device import luma_version, model_name
from rc3ds.dwarf import DwarfError
from rc3ds.image import ImageError
from rc3ds.input import MAX_STEPS, InputSyntaxError, describe_steps, parse_step
from rc3ds.probe import (
    FRAME_STALL_SECONDS,
    HELD_INPUT,
    MOST_FRAMES_A_STEP,
    NO_GAME_RUNS,
    FrameStalledError,
    InputStalledError,
    Probe,
)
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import (
    DeviceInfoResponse,
    DirectoryEntry,
    EntryKind,
    HelloResponse,
    InputStep,
    Role,
)
from rc3ds.recording import DEFAULT_INTERVAL, DEFAULT_ROOM, MEBIBYTE, RecordingError
from rc3ds.relink import RelinkError
from rc3ds.reload import Reloader, ReloadError
from rc3ds.screenshot import Screen
from rc3ds.sd_card import SdCard, TransferError
from rc3ds.studio import serving
from rc3ds.target import TargetError
from rc3ds.turns import turn
from rc3ds.variables import VariableError, Variables

HOST_VARIABLE = target.HOST_VARIABLE
CLIENT_NAME = "rc3ds"
LOG_POLL_SECONDS = 0.25
METRICS_MAX_SECONDS = 15.0
_BEYOND_THE_LAST = 0xFFFFFFFF
SCREENSHOT_FILE = Path("screenshot.png")
BURST_FILE = Path("burst.png")
KIBIBYTE = 1024
GIBIBYTE = 1024**3
INTERRUPTED = 130

Command = Callable[[Connection, argparse.Namespace], Awaitable[None]]


def _title_id(text: str) -> int:
    try:
        return int(text, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a hexadecimal title id") from None


def _describe(info: DeviceInfoResponse) -> str:
    charging = ", charging" if info.is_charging else ""
    free, total = info.sd_free_bytes / GIBIBYTE, info.sd_total_bytes / GIBIBYTE
    return "\n".join(
        [
            f"model    {model_name(info.model)}",
            f"system   {info.system_version}",
            f"luma     {luma_version(info.luma_version)}",
            f"battery  {info.battery_percent}%{charging}",
            f"wifi     {info.wifi_strength}/3",
            f"sd free  {free:.1f} of {total:.1f} GiB",
        ]
    )


def _transfer(size: int, seconds: float) -> str:
    rate = size / KIBIBYTE / max(seconds, 1e-3)
    return f"{size} bytes in {seconds:.1f} s ({rate:.0f} KiB/s)"


def _listing_line(entry: DirectoryEntry) -> str:
    if entry.kind is EntryKind.DIRECTORY:
        return f"{'':>10}  {entry.name}/"
    return f"{entry.size:>10}  {entry.name}"


def _card(console: discovery.Console) -> str:
    return (
        f"{console.address}:{console.port}  {console.name}  "
        f"{console.role.name.lower()} build {console.build}, title {console.title_id:016X}"
    )


def _print_who_uses(address: str, port: int) -> None:
    for line in usage.known(address, port):
        print(f"  {line}")


async def _discover(arguments: argparse.Namespace) -> None:
    consoles = await discovery.discover(arguments.timeout)
    if not consoles:
        raise TargetError("no console answered")
    for console in consoles:
        print(_card(console))
        _print_who_uses(console.address, console.port)


async def _bootstrap(arguments: argparse.Namespace) -> None:
    data = arguments.file.read_bytes()
    identifier = cia.title_id(data)
    address = arguments.address or bootstrap.local_address()

    def served(client: str) -> None:
        print(f"{client} downloaded {arguments.file.name}; FBI installs it now", flush=True)

    with bootstrap.CiaServer(data, arguments.file.name, address, arguments.port, served) as server:
        code = bootstrap.qr_code(server.url)
        if arguments.qr is not None:
            code.save(arguments.qr, scale=10, border=4)
        code.terminal(out=sys.stdout, compact=True)
        print(f"serving {arguments.file.name} ({identifier:016X}) at {server.url}")
        print("on the console: FBI, Remote Install, Scan QR Code", flush=True)
        if not await asyncio.to_thread(server.wait, arguments.timeout):
            raise TimeoutError(
                f"nobody downloaded {arguments.file.name} in {arguments.timeout:g} s"
            )


async def _confirm_code(code: str) -> bool:
    print(f"The console should now show the code {code}.", flush=True)
    try:
        answer = await asyncio.to_thread(
            input, f"Press A on the console if it shows {code}, B if not. Same code here? [y/N] "
        )
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


async def _pair(connection: Connection, arguments: argparse.Namespace) -> None:
    console: target.Target = arguments.console
    name = console.name or console.address
    print(f"pairing this host as {arguments.name!r} with {name}", flush=True)
    paired = await pairing.pair(
        connection, arguments.name, _confirm_code, address=console.address, name=name
    )
    store = pairing.PairingStore()
    store.keep(paired)
    print(f"paired with console {paired.console_id}; the key is kept in {store.path}")


def _pairings(arguments: argparse.Namespace) -> None:
    pairings = pairing.PairingStore().load()
    if not pairings:
        print("no console is paired with this host")
    for paired in pairings.values():
        print(f"{paired.console_id}  {paired.name}  {paired.address}  {paired.paired_at}")


def _unpair(arguments: argparse.Namespace) -> None:
    store = pairing.PairingStore()
    if arguments.all:
        print(f"forgot {store.forget_all()} console(s)")
        return
    if arguments.console_id is None:
        raise pairing.PairingError("name a console id from rc3ds pairings, or pass --all")
    prefix = arguments.console_id.lower()
    matches = [paired for key, paired in store.load().items() if key.startswith(prefix)]
    if len(matches) != 1:
        found = "no paired console" if not matches else f"{len(matches)} paired consoles"
        raise pairing.PairingError(f"{found} with an id starting {arguments.console_id!r}")
    store.forget(matches[0].console_id)
    print(f"forgot {matches[0].name} ({matches[0].console_id}); the console keeps its own record")


async def _greeting(connection: Connection) -> HelloResponse:
    """The hello the session began with, so asking again costs no round trip."""
    return connection.greeting or await connection.hello(CLIENT_NAME)


async def _require_agent(connection: Connection) -> Agent:
    hello = await _greeting(connection)
    if hello.role is not Role.AGENT:
        raise TargetError(
            f"the console runs the game {hello.title_id:016X}, not the agent: rc3ds stop ends it"
        )
    return Agent(connection)


async def _info(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _greeting(connection)
    print(f"{hello.role.name.lower():<8} build {hello.build}, title {hello.title_id:016X}")
    if hello.role is Role.AGENT:
        print(_describe(await Agent(connection).device_info()))
    _print_who_uses(connection.peer_address, connection.peer_port)


async def _install(connection: Connection, arguments: argparse.Namespace) -> None:
    agent = await _require_agent(connection)
    data = arguments.file.read_bytes()
    identifier = cia.title_id(data)
    report = await agent.install(data, title_id=identifier)
    print(
        f"installed {arguments.file.name} as {identifier:016X}: {report.size} bytes in "
        f"{report.elapsed_seconds:.1f} s (write {report.write_ms} ms, finish {report.finish_ms} ms)"
    )
    keep_build(arguments.file, identifier)
    if report.restarted_build is not None:
        print(
            f"the agent updated itself: build {report.restarted_build} answered after "
            f"{report.restart_seconds:.1f} s"
        )
        return
    if arguments.launch:
        await agent.launch(identifier, paused=arguments.paused)
        print(f"launched {identifier:016X}{_PAUSED if arguments.paused else ''}")


async def _launch(connection: Connection, arguments: argparse.Namespace) -> None:
    started = time.monotonic()
    await (await _require_agent(connection)).launch(arguments.title, paused=arguments.paused)
    print(f"launched {arguments.title:016X}{_PAUSED if arguments.paused else ''}", flush=True)
    if arguments.wait:
        await connection.close()
        await _wait_for(connection.peer_address, Role.PROBE, started, arguments.title)


_PAUSED = ", held at its first frame"


async def _require_probe(connection: Connection) -> HelloResponse:
    hello = await _greeting(connection)
    if hello.role is not Role.PROBE:
        raise TargetError("the console runs the agent, not a game that links the probe")
    return hello


async def _stop(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _greeting(connection)
    if hello.role is Role.AGENT:
        print(NO_GAME_RUNS)
        return
    started = time.monotonic()
    await Probe(connection).stop()
    print(f"stopped {hello.title_id:016X}", flush=True)
    if arguments.wait:
        await connection.close()
        await _wait_for(connection.peer_address, Role.AGENT, started)


async def _reserve(connection: Connection, arguments: argparse.Namespace) -> None:
    console_id = (await _greeting(connection)).console_id.hex()
    me = usage.whoami()
    ledger = usage.Ledger(console_id)
    print(f"the console is {ledger.reserve(me, arguments.minutes, arguments.purpose)}")
    for use in ledger.uses(but=me):
        print(f"  {use}")


def _release(arguments: argparse.Namespace) -> None:
    """Without a word to the console, which may be off or busy."""
    ledgers = usage.Ledger.all()
    chosen = arguments.host or os.environ.get(target.HOST_VARIABLE)
    if chosen:
        console = target.parse_host(chosen)
        found = usage.Ledger.at(console.address, console.port)
        ledgers = [found] if found is not None else []
    who = None if arguments.force else usage.whoami()
    ended = [kept for ledger in ledgers if (kept := ledger.release(who)) is not None]
    for kept in ended:
        print(f"released: it was {kept}")
    if not ended:
        print("nothing to release" if who is None else f"{who} has reserved no console")


async def _logs(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    probe = Probe(connection)
    text = codecs.getincrementaldecoder("utf-8")(errors="replace")
    cursor = 0
    try:
        while True:
            chunk = await probe.read_log(cursor)
            if chunk.start > cursor:
                print(f"rc3ds: {chunk.start - cursor} bytes of output were lost", file=sys.stderr)
            sys.stdout.write(text.decode(chunk.text))
            sys.stdout.flush()
            cursor = chunk.next
            if not chunk.text and not arguments.follow:
                return
            if not chunk.text:
                await asyncio.sleep(LOG_POLL_SECONDS)
    except ConnectionLostError:
        print("rc3ds: the game ended", file=sys.stderr)


async def _capture(console: Probe | Agent, screen: Screen) -> tuple[screens.Image, float]:
    started = time.monotonic()
    shot = await console.screenshot()
    if not shot.between_frames:
        print(
            "rc3ds: the game did not reach its main loop in time; the image may show a frame "
            "half drawn",
            file=sys.stderr,
        )
    return shot.image(screen), time.monotonic() - started


def _save(image: screens.Image, file: Path, screen: Screen, elapsed: float) -> None:
    file.write_bytes(screens.png(image))
    shown = "both screens" if screen == "both" else f"the {screen} screen"
    print(f"saved {shown} to {file} ({image.width}x{image.height}) in {elapsed:.2f} s")


async def _save_screenshot(probe: Probe, file: Path, screen: Screen) -> None:
    image, elapsed = await _capture(probe, screen)
    _save(image, file, screen, elapsed)


def _expectation(arguments: argparse.Namespace) -> golden.Expectation | None:
    if arguments.expect is None:
        if arguments.tolerance or arguments.allowance or arguments.ignore or arguments.update:
            raise golden.GoldenError(
                "--tolerance, --max-different, --ignore and --update need --expect GOLDEN"
            )
        return None
    return golden.Expectation(
        arguments.expect, arguments.tolerance, arguments.allowance, tuple(arguments.ignore)
    )


async def _screenshot(connection: Connection, arguments: argparse.Namespace) -> None:
    expectation = _expectation(arguments)
    hello = await _greeting(connection)
    console = Agent(connection) if hello.role is Role.AGENT else Probe(connection)
    image, elapsed = await _capture(console, arguments.screen)
    if expectation is None or arguments.file is not None:
        _save(image, arguments.file or SCREENSHOT_FILE, arguments.screen, elapsed)
    if expectation is not None:
        print(golden.check(image, expectation, update=arguments.update))


async def _metrics(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    probe = Probe(connection)
    cursor = 0
    if arguments.seconds is not None:
        cursor = (await probe.read_metrics(cursor=_BEYOND_THE_LAST)).next
        await asyncio.sleep(arguments.seconds)
    timed = await probe.read_metrics(cursor)
    if arguments.seconds is not None and timed.start > cursor:
        print(f"rc3ds: {timed.start - cursor} frames were overwritten", file=sys.stderr)
    memory = await probe.memory_status()
    await _tell_if_crashed(probe)
    budgets: list[metrics.Budget] = arguments.budgets
    summary = metrics.summarize(timed.start, timed.frames)
    if summary is None:
        print(
            f"every frame, {len(timed.frames)}, was held for stepping"
            if timed.frames
            else "no frames timed yet: the game has not called aptMainLoop twice"
        )
        print()
        print(metrics.describe_memory(memory))
        if budgets:
            raise BudgetError("no frames were timed to check the budgets against")
        return
    print(metrics.describe(summary))
    print()
    print(metrics.describe_memory(memory))
    if not budgets:
        return
    report, failed = metrics.describe_budgets(budgets, summary, memory)
    print()
    print(report)
    if failed:
        raise BudgetError(f"{failed} of {len(budgets)} budgets failed")


async def _pause(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    held = await Probe(connection).pause()
    print(f"held at frame {held.frame}")


async def _step(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    held = await Probe(connection).step(arguments.frames)
    print(f"held at frame {held.frame}")


async def _resume(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    running = await Probe(connection).resume()
    print(f"running from frame {running.frame}")


async def _tell_if_crashed(probe: Probe) -> bool:
    report = await probe.crash_report()
    if report is None:
        return False
    print(f"the game crashed, rc3ds crash tells more: {crash.headline(report)}", file=sys.stderr)
    return True


async def _state(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    probe = Probe(connection)
    if not await _tell_if_crashed(probe):
        await probe.wait_for_main_loop()
    watched = state.read(await probe.read_state())
    print(state.describe(watched, arguments.names))


async def _peek(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    variables = await Variables.of(Probe(connection), hello.title_id, known=arguments.elf)
    async for line in variables.lines(arguments.expressions):
        print(line)


async def _poke(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    async with turn(connection):
        variables = await Variables.of(Probe(connection), hello.title_id, known=arguments.elf)
        before = await variables.show(arguments.expression)
        await variables.set(arguments.expression, arguments.value)
        after = await variables.show(arguments.expression)
    print(f"{arguments.expression} = {after}, was {before}")


async def _record(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    probe = Probe(connection)
    if arguments.status:
        print(recording.describe_status(await probe.recording_status()))
        return
    if arguments.stop:
        await probe.stop_recording()
        print("stopped recording")
        return
    started = await recording.start(
        probe,
        hello.title_id,
        known=arguments.elf,
        interval=arguments.every,
        room=arguments.room * MEBIBYTE,
    )
    print(recording.describe_start(started))


async def _rewind(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    probe = Probe(connection)
    if arguments.to_change is None:
        held = await recording.rewind(probe, frames=arguments.frames, to=arguments.to)
        print(recording.describe_held(held))
        return
    variables = await Variables.of(probe, hello.title_id, known=arguments.elf)
    change = await recording.find_change(probe, variables, arguments.to_change)
    print(recording.describe_change(change))


async def _replay(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    probe = Probe(connection)
    if arguments.loop is None:
        print(recording.describe_replay(await recording.replay(probe)))
    else:
        print(recording.describe_loop(await recording.loop(probe, arguments.loop)))


async def _film(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    done = await film.film(
        Probe(connection),
        arguments.out,
        screen=arguments.screen,
        frames=arguments.frames,
        first=arguments.first,
    )
    print(film.describe(done))


async def _burst(connection: Connection, arguments: argparse.Namespace) -> None:
    await _require_probe(connection)
    taken = await burst.take(
        Probe(connection),
        frames=arguments.frames,
        quiet=arguments.quiet,
        screen=arguments.screen,
    )
    arguments.out.write_bytes(screens.png(taken.image()))
    print(f"{burst.describe(taken)}\nsaved to {arguments.out}")


async def _studio(arguments: argparse.Namespace) -> None:
    def ready(link: str) -> None:
        print(f"the studio is open at {link}\nuntil Ctrl-C", flush=True)

    console: target.Target = arguments.console
    await serving.serve(
        (console.address, console.port), arguments.elf, arguments.address, arguments.port, ready
    )


async def _profile(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    probe = Probe(connection)
    at = await profiler.slowest_frame(probe) if arguments.slowest else arguments.at
    done = await profiler.profile(
        probe, hello.title_id, frames=arguments.frames, at=at, known=arguments.elf
    )
    print(profile_report.describe(done, arguments.rows))
    if arguments.out is not None:
        profile_report.save_trace(done, arguments.out)
        print(f"\nsaved {arguments.out}; ui.perfetto.dev shows it on a time line")


async def _blame(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    found = await blame.blame(
        Probe(connection), hello.title_id, arguments.variable, known=arguments.elf
    )
    print(blame.describe(found))


async def _gdb(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)

    def ready(port: int) -> None:
        elf = attached[0].program.path
        print(
            f"the game is stopped; debug it with\n  arm-none-eabi-gdb {elf} "
            f'-ex "target remote :{port}"',
            flush=True,
        )

    async with turn(connection):
        attached = await debugger.Debugger.attach(
            Probe(connection), hello.title_id, known=arguments.elf
        )
        await gdb_server.serve(*attached, arguments.port, ready)


async def _crash(connection: Connection, arguments: argparse.Namespace) -> None:
    given = None if arguments.elf is None else running_code.ElfCode(arguments.elf)
    hello = await _require_probe(connection)
    probe = Probe(connection)
    report = await probe.crash_report()
    if report is None:
        print("the game has not crashed")
        return
    code = given or await running_code.of(probe, hello.title_id)
    print(crash.describe(report, None if code is None else crash.symbolicate(report, code)))


class ScenariosFailedError(Exception):
    """A scenario given to rc3ds test failed."""


async def _test(arguments: argparse.Namespace) -> None:
    scenarios = scenario.load_all(arguments.paths)
    console = await target.locate(arguments.host)
    tests = runner.Runner(
        console.address,
        console.port,
        arguments.artifacts,
        update_goldens=arguments.update,
        in_place=arguments.in_place,
    )
    started = time.monotonic()
    results = []
    for each in scenarios:
        result = await tests.run(each)
        print(runner.describe(result), flush=True)
        results.append(result)
    seconds = time.monotonic() - started
    print(runner.summarize(results, seconds), flush=True)
    if arguments.junit is not None:
        junit.write(arguments.junit, results, seconds)
    failed = sum(not result.passed for result in results)
    if failed:
        raise ScenariosFailedError(f"{failed} of {len(results)} scenarios failed")


class BudgetError(Exception):
    """A budget given to rc3ds metrics did not hold."""


def _minutes(text: str) -> float:
    try:
        minutes = float(text)
    except ValueError:
        minutes = 0
    if not 0 < minutes <= usage.MOST_MINUTES:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a number of minutes up to {usage.MOST_MINUTES:g}"
        )
    return minutes


def _budget(text: str) -> metrics.Budget:
    try:
        return metrics.parse_budget(text)
    except metrics.BudgetSyntaxError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _tolerance(text: str) -> int:
    if not text.isdecimal() or int(text) > golden.MOST_CHANNEL_DIFFERENCE:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a channel difference from 0 to {golden.MOST_CHANNEL_DIFFERENCE}"
        )
    return int(text)


def _allowance(text: str) -> golden.Allowance:
    try:
        return golden.parse_allowance(text)
    except golden.GoldenError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _region(text: str) -> golden.Region:
    try:
        return golden.parse_region(text)
    except golden.GoldenError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _frames(text: str) -> int:
    try:
        frames = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of frames") from None
    if not 1 <= frames <= MOST_FRAMES_A_STEP:
        raise argparse.ArgumentTypeError(f"a step runs 1 to {MOST_FRAMES_A_STEP} frames")
    return frames


def _count(text: str) -> int:
    try:
        count = int(text)
    except ValueError:
        count = 0
    if count < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of at least 1")
    return count


def _patience(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0
    if not 0 < seconds < math.inf:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds over 0")
    return seconds


def _seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
    if not 0 < seconds <= METRICS_MAX_SECONDS:
        raise argparse.ArgumentTypeError(
            f"seconds must be over 0 and at most {METRICS_MAX_SECONDS:g}, "
            "what the game keeps at 60 fps"
        )
    return seconds


def _input_step(text: str) -> InputStep:
    try:
        return parse_step(text)
    except InputSyntaxError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


async def _input(connection: Connection, arguments: argparse.Namespace) -> None:
    steps: list[InputStep] = arguments.steps
    if len(steps) > MAX_STEPS:
        raise InputSyntaxError(f"at most {MAX_STEPS} steps, not {len(steps)}")
    await _require_probe(connection)
    probe = Probe(connection)
    started = time.monotonic()
    await probe.play_input(steps)
    played = describe_steps(steps)
    if not arguments.wait and arguments.screenshot is None:
        print(f"playing {played}")
        return
    if not await probe.plays_out_input(arguments.stall):
        print(f"queued {played}: {HELD_INPUT}")
        return
    print(f"played {played}, in {time.monotonic() - started:.2f} s")
    if arguments.screenshot is not None:
        await _save_screenshot(probe, arguments.screenshot, "both")


async def _wait_for(address: str, role: Role, started: float, title_id: int | None = None) -> None:
    console = await discovery.wait_for(address, role, title_id=title_id)
    if console is None:
        raise TimeoutError(
            f"no {role.name.lower()} answered at {address} in {discovery.RETURN_TIMEOUT:g} s"
        )
    elapsed = time.monotonic() - started
    print(f"{role.name.lower()} build {console.build} answered after {elapsed:.1f} s")


async def _reload(connection: Connection, arguments: argparse.Namespace) -> None:
    hello = await _require_probe(connection)
    reloader = await Reloader.attach(
        Probe(connection), hello.title_id, build=arguments.elf, known=arguments.running
    )
    if not arguments.watch:
        print(reload.describe(await reloader.load(arguments.elf, reset=arguments.reset)))
        return
    print(f"watching {arguments.elf}; every build of it goes into the running game", flush=True)
    async for elf in reload.builds_of(arguments.elf):
        try:
            print(reload.describe(await reloader.load(elf, reset=arguments.reset)), flush=True)
        except (RelinkError, ReloadError, ImageError) as error:
            print(f"rc3ds: {error}", file=sys.stderr, flush=True)


async def _run_build(connection: Connection, arguments: argparse.Namespace) -> None:
    elf, known, paused = arguments.elf, arguments.running, arguments.paused
    if not arguments.record:
        print(deploy.describe(await deploy.run_build(connection, elf, known=known, paused=paused)))
        return
    done, started = await deploy.run_and_record(connection, elf, known=known, paused=paused)
    print(deploy.describe(done))
    print(recording.describe_start(started))


async def _delete(connection: Connection, arguments: argparse.Namespace) -> None:
    agent = await _require_agent(connection)
    await agent.delete(arguments.title)
    print(f"deleted {arguments.title:016X}")


async def _push(connection: Connection, arguments: argparse.Namespace) -> None:
    card = SdCard(connection)
    data = arguments.file.read_bytes()
    remote: str = arguments.destination
    if remote.endswith("/"):
        remote += arguments.file.name
    started = time.monotonic()
    await card.write_file(remote, data)
    elapsed = time.monotonic() - started
    print(f"pushed {arguments.file.name} to {remote}: {_transfer(len(data), elapsed)}")


async def _pull(connection: Connection, arguments: argparse.Namespace) -> None:
    card = SdCard(connection)
    local: Path = arguments.destination
    if local.is_dir():
        local /= posixpath.basename(arguments.source)
    started = time.monotonic()
    data = await card.read_file(arguments.source)
    local.write_bytes(data)
    elapsed = time.monotonic() - started
    print(f"pulled {arguments.source} to {local}: {_transfer(len(data), elapsed)}")


async def _list(connection: Connection, arguments: argparse.Namespace) -> None:
    card = SdCard(connection)
    entries = await card.list_directory(arguments.path)
    for entry in sorted(
        entries, key=lambda e: (e.kind is not EntryKind.DIRECTORY, e.name.casefold())
    ):
        print(_listing_line(entry))


async def _remove(connection: Connection, arguments: argparse.Namespace) -> None:
    card = SdCard(connection)
    await card.delete_path(arguments.path)
    print(f"deleted {arguments.path}")


async def _make_directory(connection: Connection, arguments: argparse.Namespace) -> None:
    card = SdCard(connection)
    await card.create_directory(arguments.path)
    print(f"created {arguments.path}")


_PAUSED_HELP = (
    "hold a game built with the probe at the start of its first frame, for rc3ds step or resume"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rc3ds", description="Drive the rc3ds agent on a 3DS.")
    parser.add_argument("--version", action="version", version=f"rc3ds {version('rc3ds')}")
    parser.add_argument(
        "--host",
        help="console address, optionally with :port "
        f"(default: ${HOST_VARIABLE}, else the first console discovered)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("discover", help="list the consoles on the local network")
    find.add_argument(
        "--timeout",
        type=float,
        default=discovery.DEFAULT_TIMEOUT,
        help="seconds to listen (default: %(default)s)",
    )

    first_install = commands.add_parser(
        "bootstrap", help="serve a CIA for FBI to install from a QR code, such as the agent itself"
    )
    first_install.add_argument("file", type=Path)
    first_install.add_argument(
        "--address", help="address the console reaches this machine on (default: found by route)"
    )
    first_install.add_argument(
        "--port", type=int, default=bootstrap.DEFAULT_PORT, help="HTTP port (default: %(default)s)"
    )
    first_install.add_argument("--qr", type=Path, help="also save the QR code as a PNG image")
    first_install.add_argument(
        "--timeout", type=float, default=600, help="seconds to wait (default: %(default)s)"
    )

    paired = commands.add_parser(
        "pair", help="pair this host with the console; the person there accepts with A"
    )
    paired.add_argument(
        "--name",
        default=socket.gethostname(),
        help="name the console shows for this host (default: %(default)s)",
    )
    paired.set_defaults(run=_pair)

    commands.add_parser("pairings", help="list the consoles this host is paired with")

    unpaired = commands.add_parser("unpair", help="forget a console this host is paired with")
    unpaired.add_argument("console_id", nargs="?", help="its id, or the start of it")
    unpaired.add_argument("--all", action="store_true", help="forget every console")

    commands.add_parser("info", help="show the console and agent state").set_defaults(run=_info)

    install = commands.add_parser("install", help="install a CIA")
    install.add_argument("file", type=Path)
    install.add_argument("--launch", action="store_true", help="start the title afterwards")
    install.add_argument("--paused", action="store_true", help=_PAUSED_HELP)
    install.set_defaults(run=_install)

    launch = commands.add_parser("launch", help="start an installed title")
    launch.add_argument("title", type=_title_id, help="title id in hexadecimal")
    launch.add_argument("--wait", action="store_true", help="wait until the game's probe answers")
    launch.add_argument("--paused", action="store_true", help=_PAUSED_HELP)
    launch.set_defaults(run=_launch)

    delete = commands.add_parser("delete", help="delete an installed title")
    delete.add_argument("title", type=_title_id, help="title id in hexadecimal")
    delete.set_defaults(run=_delete)

    logs = commands.add_parser("logs", help="print the running game's stdout and stderr")
    logs.add_argument(
        "--follow", "-f", action="store_true", help="keep printing until the game ends"
    )
    logs.set_defaults(run=_logs)

    screenshot = commands.add_parser(
        "screenshot", help="save what the console shows, or check it against a golden image"
    )
    screenshot.add_argument(
        "file",
        nargs="?",
        type=Path,
        help=f"PNG file to write; {SCREENSHOT_FILE} unless --expect is given",
    )
    screenshot.add_argument(
        "--screen",
        choices=get_args(Screen),
        default="both",
        help="both stacks the bottom screen under the top one",
    )
    screenshot.add_argument(
        "--expect",
        type=Path,
        metavar="GOLDEN",
        help="fail unless the screenshot matches this PNG; a mismatch leaves GOLDEN's name "
        "with .actual.png and .diff.png beside it",
    )
    screenshot.add_argument(
        "--tolerance",
        type=_tolerance,
        default=0,
        metavar="N",
        help="how far each channel may differ, 0 to 255; 0 by default",
    )
    screenshot.add_argument(
        "--max-different",
        dest="allowance",
        type=_allowance,
        metavar="N|P%",
        help="how many pixels may differ past the tolerance, as a count or a share; none by "
        "default",
    )
    screenshot.add_argument(
        "--ignore",
        type=_region,
        action="append",
        default=[],
        metavar="X,Y,W,H",
        help="a region left out of the comparison, such as a clock; may be repeated",
    )
    screenshot.add_argument(
        "--update",
        action="store_true",
        help="record the screenshot as the golden image when it is missing or does not match",
    )
    screenshot.set_defaults(run=_screenshot)

    play = commands.add_parser(
        "input",
        help="play buttons, touches and circle pad moves to the running game",
        description=(
            "Each step is PART+PART...[:FRAMES]: a button (a b x y l r zl zr start select up "
            "down left right), wait, touch=X,Y or circle=X,Y, held for FRAMES calls to "
            "hidScanInput, 1 by default. Buttons missing from the next step are released, "
            "so pressing one twice needs a wait between: a wait a."
        ),
    )
    play.add_argument("steps", nargs="+", type=_input_step, metavar="step")
    play.add_argument(
        "--no-wait",
        dest="wait",
        action="store_false",
        help="return once the game has the steps, before they play",
    )
    play.add_argument(
        "--screenshot", type=Path, metavar="FILE", help="save both screens once the steps played"
    )
    play.add_argument(
        "--stall",
        type=_patience,
        default=FRAME_STALL_SECONDS,
        metavar="SECONDS",
        help="how long the game may stay in one frame, such as one that loads, before this gives "
        f"up on it (default: {FRAME_STALL_SECONDS:g})",
    )
    play.set_defaults(run=_input)

    timed = commands.add_parser(
        "metrics",
        help="summarise the running game's frame, CPU and GPU times and its memory",
        description=(
            "Frame time is the time between two calls to aptMainLoop; CPU time is the part "
            "the main thread did not spend waiting for the GPU, the display or the system; "
            "GPU time is the time the GPU spent drawing. The game keeps its last 1024 "
            "frames, about 17 s at 60 fps."
        ),
    )
    timed.add_argument(
        "--seconds",
        type=_seconds,
        metavar="N",
        help=f"time the next N seconds, up to {METRICS_MAX_SECONDS:g}, instead of the frames kept",
    )
    timed.add_argument(
        "--assert",
        dest="budgets",
        action="append",
        default=[],
        type=_budget,
        metavar="BUDGET",
        help=(
            "fail unless NAME OP VALUE holds, such as 'frame.p95<=16.8ms', 'late==0' or "
            "'heap_used<20MiB'; NAME is frame, cpu or gpu with .p50, .p95, .p99 or .max, "
            "late, heap_used, linear_free or vram_free; repeat for several"
        ),
    )
    timed.set_defaults(run=_metrics)

    test = commands.add_parser(
        "test", help="run scenario files: steps that drive the game and check it"
    )
    test.add_argument(
        "paths",
        nargs="+",
        type=Path,
        metavar="PATH",
        help="a .toml scenario, or a directory of them",
    )
    test.add_argument(
        "--update",
        action="store_true",
        help="record each screenshot step's golden image when it is missing or does not match",
    )
    test.add_argument(
        "--in-place",
        action="store_true",
        help="where a scenario launches the game that runs already, have it start over in its "
        "process, which takes a fraction of the time",
    )
    test.add_argument(
        "--artifacts",
        type=Path,
        default=Path("rc3ds-results"),
        metavar="DIR",
        help="where a failed scenario leaves its screenshot; rc3ds-results by default",
    )
    test.add_argument(
        "--junit", type=Path, metavar="FILE", help="also write the results as JUnit XML, for CI"
    )
    test.set_defaults(run=None)

    pause = commands.add_parser(
        "pause",
        help="hold the running game at the start of its next frame",
        description=(
            "The game holds where it calls aptMainLoop, with its last frame on screen. "
            "Screenshots, logs, state and stop still answer, and the HOME Menu still works. "
            "Input played while it holds waits for the frames that read it."
        ),
    )
    pause.set_defaults(run=_pause)

    step = commands.add_parser(
        "step",
        help="run the game a number of frames, then hold it again",
        description="Input is read once a frame, so the same input and steps give the same frames.",
    )
    step.add_argument(
        "frames",
        nargs="?",
        default=1,
        type=_frames,
        help="how many frames to run, 1 by default",
    )
    step.set_defaults(run=_step)

    commands.add_parser("resume", help="let a held game run freely again").set_defaults(run=_resume)

    watched = commands.add_parser(
        "state",
        help="show the values the running game watches",
        description=(
            "A game watches values through rc3ds_game.h, from device/probe/game. Each is "
            "shown as it was at the start of the frame named, the number of frames that "
            "ended before it."
        ),
    )
    watched.add_argument("names", nargs="*", metavar="NAME", help="show only these values")
    watched.set_defaults(run=_state)

    names_help = (
        "Names are written as in the source: player.position.x, balls[2], *title, "
        "draw.c:top for one that is static to a file, update::count for one that is static "
        "to a function."
    )
    elf_help = "the build that runs, if this host did not install it"
    peeking = commands.add_parser(
        "peek",
        help="show any variable of the running game",
        description=(
            "Reads variables from the game's memory while it runs, whether or not the game "
            f"watches them. Without names, shows all those of the game. {names_help}"
        ),
    )
    peeking.add_argument("expressions", nargs="*", metavar="VARIABLE")
    peeking.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    peeking.set_defaults(run=_peek)

    poking = commands.add_parser(
        "poke",
        help="set any variable of the running game",
        description=f"Changes a variable in the game's memory while it runs. {names_help}",
    )
    poking.add_argument("expression", metavar="VARIABLE")
    poking.add_argument("value", metavar="VALUE", help="a number, a text or the name of an enum's")
    poking.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    poking.set_defaults(run=_poke)

    reloading = commands.add_parser(
        "reload",
        help="put a new build into the running game, which keeps its state",
        description=(
            "Compares the ELF with the build that runs and puts each function and constant "
            "that changed into the game, between two frames. Variables keep their values. A "
            "game that has crashed goes on from the start of its last frame, with the new code. "
            "The game must include probe.mk, which compiles it so that this works."
        ),
    )
    reloading.add_argument("elf", type=Path, metavar="GAME.elf", help="the new build")
    reloading.add_argument(
        "--watch", action="store_true", help="stay, and reload each time the ELF is built again"
    )
    reloading.add_argument(
        "--reset",
        action="append",
        default=[],
        metavar="VARIABLE",
        help="give this variable its initial value again; may be repeated",
    )
    reloading.add_argument(
        "--running",
        type=Path,
        metavar="OLD.elf",
        help="the build that runs, when rc3ds did not install it",
    )
    reloading.set_defaults(run=_reload)

    running = commands.add_parser(
        "run",
        help="run a new build from its beginning, the fastest way there is",
        description=(
            "Has the running game start over in its process: its main loop ends and main runs "
            "again, with the code of the ELF and its variables as they are at first. Works "
            "after a crash too. The game must include probe.mk and return from main once "
            "aptMainLoop returns false. Where that cannot be, installs the .cia beside the "
            "ELF and launches it."
        ),
    )
    running.add_argument("elf", type=Path, metavar="GAME.elf", help="the build to run")
    running.add_argument(
        "--paused", action="store_true", help="hold the first frame, for rc3ds step"
    )
    running.add_argument(
        "--record",
        action="store_true",
        help="record it from its first frame, for rc3ds rewind, as rc3ds record does later",
    )
    running.add_argument(
        "--running",
        type=Path,
        metavar="OLD.elf",
        help="the build that runs now, if this host neither installed nor reloaded it",
    )
    running.set_defaults(run=_run_build)
    recorded = commands.add_parser(
        "record",
        help="record the running game, to go back to any frame of it",
        description=(
            "Keeps the game's memory every few frames, by the pages that changed, and the time "
            "and the input of each frame. rc3ds rewind then takes the game back, also out of a "
            "crash, and rc3ds replay plays the same frames again. The oldest frames go when "
            "the room runs out. Video memory, files, the network and what the game's own "
            "threads are doing do not go back."
        ),
    )
    doing = recorded.add_mutually_exclusive_group()
    doing.add_argument("--status", action="store_true", help="tell what is recorded so far")
    doing.add_argument("--stop", action="store_true", help="stop, and forget the recording")
    recorded.add_argument(
        "--every",
        type=_count,
        default=DEFAULT_INTERVAL,
        metavar="FRAMES",
        help="frames between the moments kept, %(default)s by default: fewer make going back "
        "faster, more leave the game more time",
    )
    recorded.add_argument(
        "--room",
        type=_count,
        default=DEFAULT_ROOM // MEBIBYTE,
        metavar="MIB",
        help="memory of the game's heap to use, %(default)s MiB by default and at most half of "
        "what is free",
    )
    recorded.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    recorded.set_defaults(run=_record)

    rewinding = commands.add_parser(
        "rewind",
        help="take the recorded game back and hold it there",
        description=(
            "The game's memory is as it was at the start of that frame. rc3ds step and replay "
            "run the same frames again, and rc3ds resume goes on playing from there."
        ),
    )
    where = rewinding.add_mutually_exclusive_group()
    where.add_argument(
        "frames",
        nargs="?",
        type=_count,
        default=60,
        help="how many frames to go back, %(default)s by default",
    )
    where.add_argument("--to", type=int, metavar="FRAME", help="go to this frame, back or ahead")
    where.add_argument(
        "--to-change",
        metavar="VARIABLE",
        help=f"go to the last frame that changed this variable. {names_help}",
    )
    rewinding.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    rewinding.set_defaults(run=_rewind)

    replaying = commands.add_parser(
        "replay",
        help="play again what was recorded after the frame the game is held at",
        description=(
            "The frames get the time and the input they had, and the code and the variables "
            "that rc3ds reload and poke changed since. Holds after the last frame recorded."
        ),
    )
    replaying.add_argument(
        "--loop",
        nargs="?",
        const=120,
        type=_count,
        metavar="FRAMES",
        help="replay the frames that lead to this one again and again, %(const)s by default, "
        "until rc3ds pause or resume",
    )
    replaying.set_defaults(run=_replay)

    filming = commands.add_parser(
        "film",
        help="make a video of recorded frames, with every one of them",
        description=(
            "The game goes back and runs the frames again, each held until its picture is here, "
            "so the video misses none, however slow the network. Then it is where it was. A .png "
            "is an animated PNG, without loss; ffmpeg writes the rest, such as .mp4 or .gif."
        ),
    )
    filming.add_argument("out", type=Path, metavar="FILE", help="the video to write")
    filming.add_argument(
        "--frames",
        type=_count,
        default=film.DEFAULT_FRAMES,
        help="how many frames, the last ones recorded unless --from says where; %(default)s by "
        "default",
    )
    filming.add_argument(
        "--from", dest="first", type=int, metavar="FRAME", help="start at this frame"
    )
    filming.add_argument(
        "--screen",
        choices=get_args(Screen),
        default="both",
        help="what to film, %(default)s by default",
    )
    filming.set_defaults(run=_film)

    bursting = commands.add_parser(
        "burst",
        help="save frames in a row that the game presents while nobody talks to the console",
        description=(
            "Shows a flicker as the player sees it, without taking time from the game's frames. "
            "It asks the game once and falls silent. The game waits until the console was left "
            "alone for a while, keeps its next frames in memory, whole, and sends them "
            "afterwards: as many as its heap leaves room for."
        ),
    )
    bursting.add_argument(
        "out",
        nargs="?",
        type=Path,
        default=BURST_FILE,
        metavar="FILE",
        help="PNG file for all of them, side by side; %(default)s by default",
    )
    bursting.add_argument(
        "--frames",
        type=_count,
        default=burst.DEFAULT_FRAMES,
        help=f"how many, at most {burst.MOST_FRAMES}; %(default)s by default",
    )
    bursting.add_argument(
        "--quiet",
        type=float,
        default=burst.DEFAULT_QUIET,
        metavar="SECONDS",
        help="how long to leave the console alone before; %(default)g by default",
    )
    bursting.add_argument(
        "--screen",
        choices=get_args(burst.ScreenName),
        default="top",
        help="%(default)s by default",
    )
    bursting.set_defaults(run=_burst)

    profiled = commands.add_parser(
        "profile",
        help="show which functions of the running game take its time",
        description=(
            "Hooks the game's functions while it runs, with no other build, has it run some "
            "frames, and takes the hooks out. The times leave out what the hooks cost. Of a "
            "game that rc3ds record records, frames that it already ran can be profiled, "
            "such as the slowest: the game goes back to them, and then to where it was."
        ),
    )
    profiled.add_argument(
        "frames",
        nargs="?",
        type=_count,
        help=f"how many frames, by default {profiler.DEFAULT_FRAMES} to come, or "
        f"{profiler.DEFAULT_RECORDED_FRAMES} of those recorded",
    )
    which = profiled.add_mutually_exclusive_group()
    which.add_argument("--at", type=int, metavar="FRAME", help="from this recorded frame on")
    which.add_argument(
        "--slowest",
        action="store_true",
        help="from the recorded frame on that kept the CPU busy for longest",
    )
    profiled.add_argument(
        "--rows",
        type=_count,
        default=profile_report.DEFAULT_ROWS,
        metavar="N",
        help="functions to list, %(default)s by default",
    )
    profiled.add_argument(
        "--out", type=Path, metavar="TRACE.json", help="save every call too, for a trace viewer"
    )
    profiled.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    profiled.set_defaults(run=_profile)

    blaming = commands.add_parser(
        "blame",
        help="show which line changed a variable of the recorded game last",
        description=(
            "Goes back to the last frame that changed the variable, before the one the game is "
            "in, runs it twice more with the game's functions hooked, and tells which lines of "
            "the source changed it and who had called them, also in an optimized build. The "
            "game is then back where it was. It works after a crash too."
        ),
    )
    blaming.add_argument("variable", metavar="VARIABLE", help=names_help)
    blaming.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    blaming.set_defaults(run=_blame)

    working = commands.add_parser(
        "studio",
        help="open a page that shows the console live and works on its game",
        description=(
            "A browser shows both screens as they change, with the frame times, the log and the "
            "variables of the game, and plays, holds, records, rewinds, loops, films and "
            "profiles it. It stays open when the game ends and follows the next one."
        ),
    )
    working.add_argument(
        "elf",
        type=Path,
        nargs="?",
        metavar="GAME.elf",
        help="the build that runs; the studio loads each new one that you compile there",
    )
    working.add_argument(
        "--port",
        type=int,
        default=serving.DEFAULT_PORT,
        help="port of this host for the page (default: %(default)s)",
    )
    working.add_argument(
        "--address",
        default=serving.THIS_HOST,
        help="address of this host for the page, %(default)s by default, which only this host "
        "reaches; 0.0.0.0 opens it to the network, where whoever has the link, or reads it as it "
        "goes by unsealed, can play the game and change its memory",
    )
    working.set_defaults(run=None)

    debugging = commands.add_parser(
        "gdb",
        help="debug the running game with GDB, forwards and backwards",
        description=(
            "Stops the game, records it from there unless it is recorded already, and waits for "
            "a GDB or an editor that uses one to connect. Besides breakpoints and steps it may "
            "go backwards, with reverse-continue, reverse-next and reverse-step, also from a "
            "crash. When it leaves, the game runs on."
        ),
    )
    debugging.add_argument(
        "--port",
        type=int,
        default=gdb_server.DEFAULT_PORT,
        help="port of this host that GDB connects to (default: %(default)s)",
    )
    debugging.add_argument("--elf", type=Path, metavar="GAME.elf", help=elf_help)
    debugging.set_defaults(run=_gdb)

    crashed = commands.add_parser(
        "crash",
        help="show how the running game crashed, if it did",
        description=(
            "A game that crashes waits 30 s for this before it returns to the agent; "
            "rc3ds stop ends the wait sooner. With the game's ELF, the crash and the calls "
            "that led to it are shown as source lines."
        ),
    )
    crashed.add_argument(
        "--elf", type=Path, metavar="FILE", help="the game's ELF, built with debug information"
    )
    crashed.set_defaults(run=_crash)

    reserve = commands.add_parser(
        "reserve",
        help="keep the console for this project for a while",
        description="Keeps the console for this project: until it is released, or the time is "
        "over, the other projects of this user on this host can look at it but not change what "
        "it runs. Again, it starts the time anew. A project is the directory of its repository, "
        f"or ${usage.NAME_VARIABLE}.",
    )
    reserve.add_argument(
        "minutes",
        type=_minutes,
        nargs="?",
        default=usage.DEFAULT_MINUTES,
        metavar="MINUTES",
        help=f"for how long (default: {usage.DEFAULT_MINUTES:g})",
    )
    reserve.add_argument(
        "--for", dest="purpose", default="", metavar="PURPOSE", help="what for, told to the others"
    )
    reserve.set_defaults(run=_reserve)

    release = commands.add_parser("release", help="give back the console that reserve kept")
    release.add_argument(
        "--force", action="store_true", help="also when another project has reserved it"
    )

    stop = commands.add_parser("stop", help="end the running game; it returns to the agent")
    stop.add_argument(
        "--no-wait",
        dest="wait",
        action="store_false",
        help="return without waiting for the agent to answer again",
    )
    stop.set_defaults(run=_stop)

    push = commands.add_parser("push", help="copy a file to the SD card")
    push.add_argument("file", type=Path)
    push.add_argument("destination", help="SD card path; one ending in / keeps the file name")
    push.set_defaults(run=_push)

    pull = commands.add_parser("pull", help="copy a file from the SD card")
    pull.add_argument("source", help="SD card path")
    pull.add_argument(
        "destination", type=Path, nargs="?", default=Path(), help="file or directory (default: .)"
    )
    pull.set_defaults(run=_pull)

    listing = commands.add_parser("ls", help="list a directory on the SD card")
    listing.add_argument("path", nargs="?", default="/", help="SD card path (default: /)")
    listing.set_defaults(run=_list)

    remove = commands.add_parser("rm", help="delete a file or an empty directory on the SD card")
    remove.add_argument("path", help="SD card path")
    remove.set_defaults(run=_remove)

    make_directory = commands.add_parser("mkdir", help="create a directory on the SD card")
    make_directory.add_argument("path", help="SD card path")
    make_directory.set_defaults(run=_make_directory)
    return parser


async def _run(arguments: argparse.Namespace) -> None:
    if arguments.command == "discover":
        await _discover(arguments)
        return
    if arguments.command == "bootstrap":
        await _bootstrap(arguments)
        return
    if arguments.command == "test":
        await _test(arguments)
        return
    if arguments.command == "pairings":
        _pairings(arguments)
        return
    if arguments.command == "release":
        _release(arguments)
        return
    if arguments.command == "unpair":
        _unpair(arguments)
        return
    console = await target.locate(arguments.host)
    arguments.console = console
    if console.name is not None:
        print(f"rc3ds: using {console.name!r} at {console.address}", file=sys.stderr)
    if arguments.command == "studio":
        await _studio(arguments)
        return
    if arguments.command == "pair":
        opening = Connection.open(console.address, console.port)
    else:
        opening = session.connect(console.address, console.port, CLIENT_NAME)
    async with await opening as connection:
        command: Command = arguments.run
        await command(connection, arguments)


async def _run_until_told(arguments: argparse.Namespace) -> None:
    """Has a command that is told to end, or whose terminal is closed, leave the game in order
    first, as Ctrl-C does."""
    task = asyncio.current_task()
    if (
        task is not None
        and sys.platform != "win32"
        and threading.current_thread() is threading.main_thread()
    ):
        for told in (signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(told) is signal.SIG_DFL:
                asyncio.get_running_loop().add_signal_handler(told, task.cancel)
    await _run(arguments)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    try:
        asyncio.run(_run_until_told(arguments))
    except (KeyboardInterrupt, asyncio.CancelledError):
        return INTERRUPTED
    except (
        RemoteError,
        ConnectionLostError,
        ProtocolError,
        TransferError,
        cia.CiaError,
        TargetError,
        InputSyntaxError,
        InputStalledError,
        FrameStalledError,
        symbols.SymbolsError,
        BudgetError,
        state.StateError,
        golden.GoldenError,
        scenario.ScenarioError,
        ScenariosFailedError,
        pairing.PairingError,
        ImageError,
        RelinkError,
        DwarfError,
        VariableError,
        ReloadError,
        RecordingError,
        movie.MovieError,
        profiler.ProfileError,
        blame.BlameError,
        program.DebuggerError,
        OSError,
    ) as error:
        print(f"rc3ds: {str(error) or type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
