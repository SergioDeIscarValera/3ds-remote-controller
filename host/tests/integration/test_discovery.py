import asyncio
import socket
import time

from rc3ds.discovery import discover, wait_for
from rc3ds.protocol.frame import FrameHeader, FrameKind
from rc3ds.protocol.messages import DiscoverResponse, Role

LOOPBACK = "127.0.0.1"
SHORT_TIMEOUT = 0.6


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((LOOPBACK, 0))
        port: int = probe.getsockname()[1]
        return port


def announcement(name: str, port: int, role: Role = Role.AGENT) -> bytes:
    card = DiscoverResponse(role=role, build=1, title_id=2, port=port, name=name).encode()
    return FrameHeader(FrameKind.EVENT, DiscoverResponse.TYPE, 0, len(card)).encode() + card


async def test_finds_the_simulator_by_querying_it(simulator_port: int) -> None:
    consoles = await discover(
        SHORT_TIMEOUT, targets=[LOOPBACK], port=simulator_port, listen_port=None
    )

    assert [(c.address, c.port, c.name) for c in consoles] == [
        (LOOPBACK, simulator_port, "simulator")
    ]


async def test_first_only_returns_as_soon_as_a_console_answers(simulator_port: int) -> None:
    started = time.monotonic()

    consoles = await discover(
        5.0, first_only=True, targets=[LOOPBACK], port=simulator_port, listen_port=None
    )

    assert len(consoles) == 1
    assert time.monotonic() - started < 1.0


async def test_hears_announcements_without_querying() -> None:
    listen_port = free_udp_port()

    async def announce_later() -> None:
        await asyncio.sleep(0.1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as announcer:
            announcer.sendto(announcement("kitchen", 4000), (LOOPBACK, listen_port))
            announcer.sendto(announcement("kitchen", 4000), (LOOPBACK, listen_port))

    announcing = asyncio.create_task(announce_later())
    consoles = await discover(SHORT_TIMEOUT, targets=[], listen_port=listen_port)
    await announcing

    assert [(c.port, c.name) for c in consoles] == [(4000, "kitchen")]


async def test_a_silent_network_gives_an_empty_list() -> None:
    consoles = await discover(
        SHORT_TIMEOUT, targets=[LOOPBACK], port=free_udp_port(), listen_port=None
    )

    assert consoles == []


async def test_a_listen_port_held_by_another_program_falls_back_to_queries(
    simulator_port: int,
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
        holder.bind(("", 0))
        held_port = holder.getsockname()[1]

        consoles = await discover(
            SHORT_TIMEOUT, targets=[LOOPBACK], port=simulator_port, listen_port=held_port
        )

    assert len(consoles) == 1


async def test_waiting_for_a_role_ignores_the_others_until_it_comes() -> None:
    listen_port = free_udp_port()

    async def agent_then_probe() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as announcer:
            for role in (Role.AGENT, Role.AGENT, Role.PROBE):
                await asyncio.sleep(0.1)
                announcer.sendto(announcement("kitchen", 4000, role), (LOOPBACK, listen_port))

    started = time.monotonic()
    announcing = asyncio.create_task(agent_then_probe())
    console = await wait_for(
        LOOPBACK, Role.PROBE, timeout=5.0, port=free_udp_port(), listen_port=listen_port
    )
    await announcing

    assert console is not None
    assert console.role is Role.PROBE
    assert time.monotonic() - started < 1.0


async def test_waiting_gives_up_after_its_timeout() -> None:
    console = await wait_for(
        LOOPBACK, Role.PROBE, timeout=SHORT_TIMEOUT, port=free_udp_port(), listen_port=None
    )

    assert console is None
