"""Runs a new build of a game the fastest way the console allows.

The game that runs starts over with it when it can, which takes a fraction of a second.
Otherwise the package beside the ELF is installed and launched, which takes seconds.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from rc3ds import cia, discovery, recording, session
from rc3ds.agent import Agent
from rc3ds.builds import keep_build
from rc3ds.connection import Connection, RemoteError
from rc3ds.dwarf import DwarfError
from rc3ds.image import ImageError
from rc3ds.probe import Probe
from rc3ds.protocol.messages import Role
from rc3ds.relink import RelinkError
from rc3ds.reload import Reloader, ReloadError, StartedOver, describe_start
from rc3ds.target import TargetError

CANNOT_START_OVER = (ReloadError, RelinkError, DwarfError, ImageError, RemoteError)
"""Why a game that runs may have to be launched instead."""


@dataclass(frozen=True, slots=True)
class Launched:
    title_id: int
    size: int
    port: int
    seconds: float
    """Until the new game answered."""
    reason: str
    """Why the game that ran could not start over; empty when none ran."""


async def run_build(
    connection: Connection,
    elf: Path,
    *,
    known: Path | None = None,
    paused: bool = False,
    client_name: str = "rc3ds",
) -> StartedOver | Launched:
    """Runs a build from its beginning. known is the build that runs, for a host that
    neither installed nor reloaded it."""
    package = elf.with_suffix(".cia")
    title_id = cia.title_id(package.read_bytes()) if package.exists() else None
    probe = Probe(connection, client_name=client_name)
    hello = connection.greeting or await probe.hello()
    reason = ""
    if hello.role is Role.PROBE and title_id in (None, hello.title_id):
        try:
            reloader = await Reloader.attach(probe, hello.title_id, build=elf, known=known)
            return await reloader.start_over(elf, paused=paused)
        except CANNOT_START_OVER as error:
            if title_id is None:
                raise
            reason = str(error)
    if title_id is None:
        raise TargetError(f"no game runs that could start over, and there is no {package}")
    return await _launch(connection, package, title_id, paused, reason, client_name)


async def run_and_record(
    connection: Connection,
    elf: Path,
    *,
    known: Path | None = None,
    paused: bool = False,
    client_name: str = "rc3ds",
) -> tuple[StartedOver | Launched, recording.Started]:
    """Runs a build from its beginning and records it from its first frame on."""
    done = await run_build(connection, elf, known=known, paused=True, client_name=client_name)
    if isinstance(done, StartedOver):
        return done, await _record(connection, elf, paused, client_name)
    address = connection.peer_address
    async with await session.connect(address, done.port, client_name) as running:
        return done, await _record(running, elf, paused, client_name)


async def _record(
    connection: Connection, elf: Path, paused: bool, client_name: str
) -> recording.Started:
    probe = Probe(connection, client_name=client_name)
    hello = connection.greeting or await probe.hello()
    try:
        await probe.wait_for_main_loop()
        return await recording.start(probe, hello.title_id, known=elf)
    finally:
        if not paused:
            await probe.resume()


async def _launch(
    connection: Connection,
    package: Path,
    title_id: int,
    paused: bool,
    reason: str,
    client_name: str,
) -> Launched:
    started = time.monotonic()
    address = connection.peer_address
    if connection.greeting is not None and connection.greeting.role is Role.PROBE:
        await Probe(connection, client_name=client_name).stop()
        await connection.close()
        port = await _wait_for(address, Role.AGENT)
        connection = await session.connect(address, port, client_name)
    async with connection:
        agent = Agent(connection, client_name=client_name)
        installed = await agent.install(package.read_bytes(), title_id=title_id)
        keep_build(package, title_id)
        await agent.launch(title_id, paused=paused)
    port = await _wait_for(address, Role.PROBE, title_id)
    return Launched(title_id, installed.size, port, time.monotonic() - started, reason)


async def _wait_for(address: str, role: Role, title_id: int | None = None) -> int:
    console = await discovery.wait_for(address, role, title_id=title_id)
    if console is None:
        raise TimeoutError(
            f"no {role.name.lower()} answered at {address} in {discovery.RETURN_TIMEOUT:g} s"
        )
    return console.port


def describe(done: StartedOver | Launched) -> str:
    if isinstance(done, StartedOver):
        return describe_start(done)
    ran = f"installed and launched {done.title_id:016X} in {done.seconds:.1f} s"
    return f"{ran}, since {done.reason}" if done.reason else ran
