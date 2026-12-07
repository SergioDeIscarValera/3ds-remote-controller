"""Chooses the console to talk to: a given address, $RC3DS_HOST, or discovery."""

from __future__ import annotations

import os
from dataclasses import dataclass

from rc3ds import discovery
from rc3ds.protocol.messages import DEFAULT_PORT

HOST_VARIABLE = discovery.HOST_VARIABLE
_PORTS = range(1, 65536)


class TargetError(Exception):
    """No console could be chosen."""


@dataclass(frozen=True, slots=True)
class Target:
    address: str
    port: int
    name: str | None = None


def parse_host(text: str) -> Target:
    """Reads "address", "address:port", "[ipv6]" or "[ipv6]:port"."""
    if text.startswith("["):
        address, closed, rest = text[1:].partition("]")
        if not closed or (rest and not rest.startswith(":")):
            raise TargetError(f"{text!r} is not a valid console address")
        port = rest[1:] if rest else None
    elif text.count(":") == 1:
        address, _, port = text.partition(":")
    else:
        address, port = text, None
    if not address:
        raise TargetError(f"{text!r} has no console address")
    return Target(address, DEFAULT_PORT if port is None else _port(port, text))


def _port(port: str, text: str) -> int:
    if port.isascii() and port.isdecimal() and int(port) in _PORTS:
        return int(port)
    raise TargetError(f"{text!r} does not end in a port between 1 and 65535")


async def locate(host: str | None = None) -> Target:
    """Uses host, else $RC3DS_HOST, else the first console that discovery finds."""
    chosen = host or os.environ.get(HOST_VARIABLE)
    if chosen:
        return parse_host(chosen)
    consoles = await discovery.discover(first_only=True)
    if not consoles:
        raise TargetError(
            "no console found on the local network: the RC3DS Agent app must be open "
            "and the console on the same network"
        )
    console = consoles[0]
    return Target(console.address, console.port, console.name)
