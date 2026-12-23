import asyncio
import socket
from collections.abc import Iterator

import pytest

from rc3ds import radio
from rc3ds.connection import Connection

HERE = "127.0.0.1"


@pytest.fixture
def console(monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    """Gets the datagrams that keep a console awake, which are sent more often than usual."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as console:
        console.bind((HERE, 0))
        console.setblocking(False)
        monkeypatch.setattr(radio, "_DISCARD", console.getsockname()[1])
        monkeypatch.setattr(radio, "PERIOD", 0.01)
        yield console


def received(console: socket.socket) -> int:
    count = 0
    while True:
        try:
            console.recv(1)
        except BlockingIOError:
            return count
        count += 1


def test_a_connection_keeps_the_radio_awake_until_it_ends(console: socket.socket) -> None:
    async def scenario() -> None:
        ends = []
        server = await asyncio.start_server(lambda *end: ends.append(end), HERE, 0)
        connection = await Connection.open(HERE, server.sockets[0].getsockname()[1])
        await asyncio.sleep(0.1)
        assert received(console) > 1
        await connection.close()
        await asyncio.sleep(0.05)
        received(console)
        await asyncio.sleep(0.05)
        assert received(console) == 0
        server.close()

    asyncio.run(scenario())


def test_a_vigil_ends_a_while_after_the_last_use(console: socket.socket) -> None:
    async def scenario() -> None:
        vigil = radio.Vigil(seconds=0.1)
        vigil.begin(HERE)
        await asyncio.sleep(0.07)
        vigil.begin(HERE)
        received(console)
        await asyncio.sleep(0.07)
        assert received(console) > 1
        await asyncio.sleep(0.1)
        received(console)
        await asyncio.sleep(0.05)
        assert received(console) == 0

    asyncio.run(scenario())
