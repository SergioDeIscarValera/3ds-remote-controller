"""Finds consoles running the agent on the local network.

Each agent broadcasts its card every couple of seconds and answers discover
queries. Consoles in Wi-Fi power saving miss most broadcast queries, so the
announcements are what make discovery reliable; queries only make it faster.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import DEFAULT_PORT, DiscoverRequest, DiscoverResponse, Role

HOST_VARIABLE = "RC3DS_HOST"
BROADCAST = "255.255.255.255"
ANNOUNCE_INTERVAL_SECONDS = 2.0
DEFAULT_TIMEOUT = ANNOUNCE_INTERVAL_SECONDS + 0.5
QUERY_INTERVAL_SECONDS = 0.5

RETURN_TIMEOUT = 30.0

_QUERY = FrameHeader(FrameKind.REQUEST, DiscoverRequest.TYPE, 1, 0).encode()
_Address = tuple[str, int]


@dataclass(frozen=True, slots=True)
class Console:
    address: str
    port: int
    role: Role
    build: int
    title_id: int
    name: str


def parse(datagram: bytes, address: str) -> Console | None:
    """Reads a discover reply or announcement; anything else gives None."""
    if len(datagram) < HEADER_SIZE:
        return None
    try:
        header = FrameHeader.decode(datagram[:HEADER_SIZE])
        if (
            header.type != DiscoverResponse.TYPE
            or header.kind is FrameKind.REQUEST
            or header.payload_length != len(datagram) - HEADER_SIZE
        ):
            return None
        card = DiscoverResponse.decode(datagram[HEADER_SIZE:])
    except (ProtocolError, ValueError):
        return None
    return Console(address, card.port, card.role, card.build, card.title_id, card.name)


Match = Callable[[Console], bool]


class _Collector(asyncio.DatagramProtocol):
    def __init__(
        self, found: dict[_Address, Console], arrived: asyncio.Event, match: Match | None
    ) -> None:
        self._found = found
        self._arrived = arrived
        self._match = match

    def datagram_received(self, data: bytes, addr: _Address) -> None:
        console = parse(data, addr[0])
        if console is not None and (self._match is None or self._match(console)):
            self._found[(console.address, console.port)] = console
            self._arrived.set()

    def error_received(self, exc: Exception) -> None:
        """An unreachable target must not end the search for the others."""


def _announcement_listener(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        listener.bind(("", port))
    except OSError:
        listener.close()
        raise
    return listener


async def discover(
    timeout: float = DEFAULT_TIMEOUT,
    *,
    first_only: bool = False,
    targets: Sequence[str] = (BROADCAST,),
    port: int = DEFAULT_PORT,
    listen_port: int | None = DEFAULT_PORT,
    match: Match | None = None,
) -> list[Console]:
    """Queries targets and listens for announcements until timeout.

    With first_only, returns as soon as one console is found. With match, only
    the consoles it accepts count. When another program holds listen_port,
    only the queries are used.
    """
    loop = asyncio.get_running_loop()
    found: dict[_Address, Console] = {}
    arrived = asyncio.Event()
    transports: list[asyncio.DatagramTransport] = []

    def collector() -> _Collector:
        return _Collector(found, arrived, match)

    try:
        querier, _ = await loop.create_datagram_endpoint(
            collector, local_addr=("0.0.0.0", 0), allow_broadcast=True
        )
        transports.append(querier)
        if listen_port is not None:
            with contextlib.suppress(OSError):
                listener, _ = await loop.create_datagram_endpoint(
                    collector, sock=_announcement_listener(listen_port)
                )
                transports.append(listener)

        deadline = loop.time() + timeout
        while (remaining := deadline - loop.time()) > 0:
            for target in targets:
                querier.sendto(_QUERY, (target, port))
            pause = min(QUERY_INTERVAL_SECONDS, remaining)
            if not first_only:
                await asyncio.sleep(pause)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(arrived.wait(), pause)
            if found:
                break
    finally:
        for transport in transports:
            transport.close()
    return sorted(found.values(), key=lambda console: (console.name, console.address, console.port))


async def wait_for(
    address: str,
    role: Role,
    *,
    title_id: int | None = None,
    timeout: float = RETURN_TIMEOUT,
    port: int = DEFAULT_PORT,
    listen_port: int | None = DEFAULT_PORT,
) -> Console | None:
    """Waits until the console at address serves role, such as the agent after a game ends."""

    def wanted(console: Console) -> bool:
        return (
            console.address == address
            and console.role is role
            and (title_id is None or console.title_id == title_id)
        )

    found = await discover(
        timeout,
        first_only=True,
        targets=(address, BROADCAST),
        port=port,
        listen_port=listen_port,
        match=wanted,
    )
    return found[0] if found else None
