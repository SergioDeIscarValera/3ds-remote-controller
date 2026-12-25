"""One connection to the simulated console, used by several programs at once."""

from __future__ import annotations

import asyncio
import contextlib
import stat
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest

from rc3ds import cli, session, sharing
from rc3ds.agent import Agent
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.places import place
from rc3ds.probe import Probe
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    FileWriteBeginRequest,
    FileWriteBeginResponse,
    FileWriteChunkRequest,
    FileWriteChunkResponse,
    FileWriteFinishRequest,
    FileWriteFinishResponse,
    PingRequest,
    PingResponse,
    Role,
    StopsGoOnRequest,
    StopsSetRequest,
)
from rc3ds.screenshot import Mirror, take_whole
from rc3ds.sharing import Sharing

HOST = "127.0.0.1"


@pytest.fixture
async def shared(probe_port: int) -> AsyncIterator[Connection]:
    """The connection that is shared, straight to the game."""
    async with await session.connect(HOST, probe_port, "the one") as owner, Sharing(owner):
        yield owner


async def guest_of(owner: Connection) -> Connection:
    return await session.connect(HOST, owner.peer_port, "another")


async def test_a_program_goes_through_the_one_that_shares(shared: Connection) -> None:
    async with await guest_of(shared) as guest:
        assert guest.borrowed
        assert not shared.borrowed
        assert (guest.peer_address, guest.peer_port) == (HOST, shared.peer_port)
        assert guest.greeting is not None
        assert guest.greeting.role is Role.PROBE
        paused = await Probe(guest).pause()

    assert (await Probe(shared).frame_control()).frame == paused.frame


async def test_guests_and_owner_ask_at_once(shared: Connection) -> None:
    async def ping(connection: Connection, tokens: range) -> None:
        answered: list[int] = []
        await connection.pipeline(
            map(PingRequest, tokens), PingResponse, lambda reply: answered.append(reply.token)
        )
        assert answered == list(tokens)

    async with await guest_of(shared) as one, await guest_of(shared) as other:
        await asyncio.gather(
            ping(shared, range(50)), ping(one, range(100, 150)), ping(other, range(200, 250))
        )


async def test_pictures_asked_for_at_once_do_not_mix(shared: Connection) -> None:
    await Probe(shared).pause()
    alone = await take_whole(shared)

    async with await guest_of(shared) as one, await guest_of(shared) as other:
        for _ in range(5):
            taken = await asyncio.gather(
                Mirror().look(shared), Mirror().look(one), take_whole(other), take_whole(one)
            )
            assert all(each == alone for each in taken)


async def answer_pings_slowly(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(asyncio.IncompleteReadError):
        while True:
            request = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
            token = await reader.readexactly(request.payload_length)
            await asyncio.sleep(0.2)
            writer.write(replace(request, kind=FrameKind.RESPONSE).encode() + token)
    writer.close()


async def test_the_owner_is_patient_while_a_guest_keeps_the_console_busy() -> None:
    server = await asyncio.start_server(answer_pings_slowly, HOST, 0)
    async with server, await Connection.open(*server.sockets[0].getsockname()) as owner:
        with pytest.raises(TimeoutError):
            await owner.request(PingRequest(1), PingResponse, timeout=0.05)

        of_a_guest = asyncio.create_task(owner.forward(PingRequest.TYPE, PingRequest(2).encode()))
        await asyncio.sleep(0)
        with pytest.raises(TimeoutError):
            await owner.request(PingRequest(3), PingResponse, timeout=0.15)
        assert of_a_guest.done()


async def test_what_the_console_refuses_the_guest_hears(shared: Connection) -> None:
    async with await guest_of(shared) as guest:
        with pytest.raises(RemoteError):
            await Probe(guest).read_memory(0x10, 4)


async def test_who_waits_for_the_console_goes_through_who_gets_it_first(probe_port: int) -> None:
    async with await session.connect(HOST, probe_port, "the one") as owner:
        waiting = asyncio.create_task(session.connect(HOST, probe_port, "another"))
        await asyncio.sleep(0.1)
        assert not waiting.done()

        async with Sharing(owner), asyncio.timeout(2), await waiting as guest:
            assert guest.borrowed


async def test_a_command_works_meanwhile(
    shared: Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--host", f"{HOST}:{shared.peer_port}", "step", "2"]

    assert await asyncio.to_thread(cli.main, arguments) == 0

    assert "frame" in capsys.readouterr().out


async def test_guests_lose_the_console_with_the_owner(probe_port: int) -> None:
    async with await session.connect(HOST, probe_port, "the one") as owner:
        async with Sharing(owner):
            guest = await guest_of(owner)
        with pytest.raises(ConnectionLostError):
            await Probe(guest).frame_control()
        await guest.close()

        assert await sharing.join(HOST, probe_port) is None


async def test_what_a_guest_leaves_unfinished_is_in_nobodys_way(simulator_port: int) -> None:
    async with await session.connect(HOST, simulator_port, "the one") as owner, Sharing(owner):
        guest = await guest_of(owner)
        await guest.request(FileWriteBeginRequest("/half", 100), FileWriteBeginResponse)
        await guest.close()

        async with await guest_of(owner) as after:
            await Agent(after, client_name="the next").write_file("/whole", b"all of it")
        assert await Agent(owner, client_name="the one").read_file("/whole") == b"all of it"


async def test_the_game_forgets_the_stops_of_a_guest_that_vanished() -> None:
    asked: list[tuple[int, bytes]] = []

    async def agree(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(asyncio.IncompleteReadError):
            while True:
                request = FrameHeader.decode(await reader.readexactly(HEADER_SIZE))
                asked.append((request.type, await reader.readexactly(request.payload_length)))
                answer = replace(request, kind=FrameKind.RESPONSE, payload_length=0)
                writer.write(answer.encode())
        writer.close()

    server = await asyncio.start_server(agree, HOST, 0)
    async with (
        server,
        await Connection.open(*server.sockets[0].getsockname()) as owner,
        Sharing(owner),
    ):
        guest = await sharing.join(HOST, owner.peer_port)
        assert guest is not None
        stops = StopsSetRequest(0, 0, 3, 0, 0, 1)
        nothing = StopsSetRequest(0, 0, 0, 0, 0, 0)
        await guest.forward(stops.TYPE, stops.encode())
        await guest.close()

        async with asyncio.timeout(5):
            while len(asked) < 3:
                await asyncio.sleep(0.01)

    assert asked == [
        (stops.TYPE, stops.encode()),
        (nothing.TYPE, nothing.encode()),
        (StopsGoOnRequest.TYPE, b""),
    ]


async def test_a_guest_that_finished_leaves_the_connection_open(simulator_port: int) -> None:
    async with await session.connect(HOST, simulator_port, "the one") as owner, Sharing(owner):
        async with await guest_of(owner) as guest:
            await Agent(guest, client_name="another").write_file("/whole", b"all of it")

        await asyncio.sleep(0.05)
        assert await Agent(owner, client_name="the one").read_file("/whole") == b"all of it"


async def test_a_guest_that_was_refused_ends_nothing_of_another(simulator_port: int) -> None:
    async with (
        await session.connect(HOST, simulator_port, "the one") as owner,
        Sharing(owner),
        await guest_of(owner) as writes,
    ):
        await writes.request(FileWriteBeginRequest("/whole", 3), FileWriteBeginResponse)
        async with await guest_of(owner) as refused:
            with pytest.raises(RemoteError):
                await refused.request(FileWriteBeginRequest("/other", 5), FileWriteBeginResponse)
        await asyncio.sleep(0.05)

        await writes.request(FileWriteChunkRequest(b"all"), FileWriteChunkResponse)
        await writes.request(FileWriteFinishRequest(), FileWriteFinishResponse)
        assert await Agent(owner, client_name="the one").read_file("/whole") == b"all"


async def test_the_name_of_a_console_leads_to_the_program_that_shares_it(
    shared: Connection,
) -> None:
    async with await session.connect("localhost", shared.peer_port, "another") as guest:
        assert guest.borrowed
        assert guest.peer_address == HOST

    assert await sharing.join("no.such.console.invalid", shared.peer_port) is None


async def test_only_this_user_reaches_the_shared_connection(
    probe_port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    (tmp_path / "rc3ds").mkdir(mode=0o775)
    async with await session.connect(HOST, probe_port, "the one") as owner, Sharing(owner):
        socket = place(HOST, "sock", probe_port)
        assert stat.S_IMODE(socket.stat().st_mode) == 0o600
        assert stat.S_IMODE(socket.parent.stat().st_mode) == 0o700


async def test_a_socket_that_nobody_serves_is_no_trouble(
    probe_port: int, shared: Connection, tmp_path: Path
) -> None:
    abandoned = place(HOST, "sock", probe_port)
    left = tmp_path / "left"
    abandoned.rename(left)
    abandoned.touch()

    assert await sharing.join(HOST, probe_port) is None
