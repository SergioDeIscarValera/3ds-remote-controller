from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from rc3ds import cia, discovery
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import DEFAULT_PORT, DeviceInfoResponse

HOST_VARIABLE = "RC3DS_HOST"
MODEL_NAMES = ("3DS", "3DS XL", "New 3DS", "2DS", "New 3DS XL", "New 2DS XL")
GIBIBYTE = 1024**3

Command = Callable[[Agent, argparse.Namespace], Awaitable[None]]


class NoConsoleError(Exception):
    """Discovery found no console to talk to."""


def _title_id(text: str) -> int:
    try:
        return int(text, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a hexadecimal title id") from None


def _luma_version(packed: int) -> str:
    if packed == 0:
        return "not detected"
    return f"{packed >> 24}.{packed >> 16 & 0xFF}.{packed >> 8 & 0xFF}"


def _describe(info: DeviceInfoResponse) -> str:
    model = MODEL_NAMES[info.model] if info.model < len(MODEL_NAMES) else f"model {info.model}"
    charging = ", charging" if info.is_charging else ""
    free, total = info.sd_free_bytes / GIBIBYTE, info.sd_total_bytes / GIBIBYTE
    return "\n".join(
        [
            f"model    {model}",
            f"system   {info.system_version}",
            f"luma     {_luma_version(info.luma_version)}",
            f"battery  {info.battery_percent}%{charging}",
            f"wifi     {info.wifi_strength}/3",
            f"sd free  {free:.1f} of {total:.1f} GiB",
        ]
    )


def _card(console: discovery.Console) -> str:
    return (
        f"{console.address}:{console.port}  {console.name}  "
        f"{console.role.name.lower()} build {console.build}, title {console.title_id:016X}"
    )


async def _discover(arguments: argparse.Namespace) -> None:
    consoles = await discovery.discover(arguments.timeout)
    if not consoles:
        raise NoConsoleError("no console answered")
    for console in consoles:
        print(_card(console))


async def _info(agent: Agent, arguments: argparse.Namespace) -> None:
    hello = await agent.hello()
    print(f"agent    build {hello.build}, title {hello.title_id:016X}")
    print(_describe(await agent.device_info()))


async def _install(agent: Agent, arguments: argparse.Namespace) -> None:
    data = arguments.file.read_bytes()
    identifier = cia.title_id(data)
    report = await agent.install(data)
    print(
        f"installed {arguments.file.name} as {identifier:016X}: {report.size} bytes in "
        f"{report.elapsed_seconds:.1f} s (write {report.write_ms} ms, finish {report.finish_ms} ms)"
    )
    if arguments.launch:
        await agent.launch(identifier)
        print(f"launched {identifier:016X}")


async def _launch(agent: Agent, arguments: argparse.Namespace) -> None:
    await agent.launch(arguments.title)
    print(f"launched {arguments.title:016X}")


async def _delete(agent: Agent, arguments: argparse.Namespace) -> None:
    await agent.delete(arguments.title)
    print(f"deleted {arguments.title:016X}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rc3ds", description="Drive the rc3ds agent on a 3DS.")
    parser.add_argument(
        "--host",
        default=os.environ.get(HOST_VARIABLE),
        help=f"address of the console (default: ${HOST_VARIABLE}, else the first one discovered)",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("discover", help="list the consoles on the local network")
    find.add_argument(
        "--timeout",
        type=float,
        default=discovery.DEFAULT_TIMEOUT,
        help="seconds to listen (default: %(default)s)",
    )

    commands.add_parser("info", help="show the console and agent state").set_defaults(run=_info)

    install = commands.add_parser("install", help="install a CIA")
    install.add_argument("file", type=Path)
    install.add_argument("--launch", action="store_true", help="start the title afterwards")
    install.set_defaults(run=_install)

    launch = commands.add_parser("launch", help="start an installed title")
    launch.add_argument("title", type=_title_id, help="title id in hexadecimal")
    launch.set_defaults(run=_launch)

    delete = commands.add_parser("delete", help="delete an installed title")
    delete.add_argument("title", type=_title_id, help="title id in hexadecimal")
    delete.set_defaults(run=_delete)
    return parser


async def _address(arguments: argparse.Namespace) -> tuple[str, int]:
    if arguments.host:
        return arguments.host, arguments.port
    consoles = await discovery.discover(first_only=True)
    if not consoles:
        raise NoConsoleError(f"no console found on the network: pass --host or set {HOST_VARIABLE}")
    console = consoles[0]
    print(f"rc3ds: using {console.name!r} at {console.address}", file=sys.stderr)
    return console.address, console.port


async def _run(arguments: argparse.Namespace) -> None:
    if arguments.command == "discover":
        await _discover(arguments)
        return
    host, port = await _address(arguments)
    async with await Connection.open(host, port) as connection:
        command: Command = arguments.run
        await command(Agent(connection), arguments)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    try:
        asyncio.run(_run(arguments))
    except (
        RemoteError,
        ConnectionLostError,
        ProtocolError,
        cia.CiaError,
        NoConsoleError,
        OSError,
    ) as error:
        print(f"rc3ds: {error or type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
