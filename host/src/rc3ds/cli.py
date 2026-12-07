from __future__ import annotations

import argparse
import asyncio
import posixpath
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from rc3ds import bootstrap, cia, discovery, target
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.device import luma_version, model_name
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import DeviceInfoResponse, DirectoryEntry, EntryKind
from rc3ds.target import TargetError

HOST_VARIABLE = target.HOST_VARIABLE
KIBIBYTE = 1024
GIBIBYTE = 1024**3

Command = Callable[[Agent, argparse.Namespace], Awaitable[None]]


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


async def _discover(arguments: argparse.Namespace) -> None:
    consoles = await discovery.discover(arguments.timeout)
    if not consoles:
        raise TargetError("no console answered")
    for console in consoles:
        print(_card(console))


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


async def _push(agent: Agent, arguments: argparse.Namespace) -> None:
    data = arguments.file.read_bytes()
    remote: str = arguments.destination
    if remote.endswith("/"):
        remote += arguments.file.name
    started = time.monotonic()
    await agent.write_file(remote, data)
    elapsed = time.monotonic() - started
    print(f"pushed {arguments.file.name} to {remote}: {_transfer(len(data), elapsed)}")


async def _pull(agent: Agent, arguments: argparse.Namespace) -> None:
    local: Path = arguments.destination
    if local.is_dir():
        local /= posixpath.basename(arguments.source)
    started = time.monotonic()
    data = await agent.read_file(arguments.source)
    local.write_bytes(data)
    elapsed = time.monotonic() - started
    print(f"pulled {arguments.source} to {local}: {_transfer(len(data), elapsed)}")


async def _list(agent: Agent, arguments: argparse.Namespace) -> None:
    entries = await agent.list_directory(arguments.path)
    for entry in sorted(
        entries, key=lambda e: (e.kind is not EntryKind.DIRECTORY, e.name.casefold())
    ):
        print(_listing_line(entry))


async def _remove(agent: Agent, arguments: argparse.Namespace) -> None:
    await agent.delete_path(arguments.path)
    print(f"deleted {arguments.path}")


async def _make_directory(agent: Agent, arguments: argparse.Namespace) -> None:
    await agent.create_directory(arguments.path)
    print(f"created {arguments.path}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rc3ds", description="Drive the rc3ds agent on a 3DS.")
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
    console = await target.locate(arguments.host)
    if console.name is not None:
        print(f"rc3ds: using {console.name!r} at {console.address}", file=sys.stderr)
    async with await Connection.open(console.address, console.port) as connection:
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
        TargetError,
        OSError,
    ) as error:
        print(f"rc3ds: {error or type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
