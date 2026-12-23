"""What GDB asks and is told, with a game that an emulated processor runs."""

import asyncio
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import cast

import pytest

from rc3ds import gdb_server
from rc3ds.debugger import Debugger
from rc3ds.probe import Probe
from tests.recorded_game import RecordedGame
from tests.test_debugger import IMAGE, PROGRAM, Helper, address

STOPPED = b"T05thread:1;"
INTERRUPTED = b"T02thread:1;"
PATIENCE = 10.0


class Gdb:
    """GDB's end of the connection."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self.told = ""

    async def ask(self, packet: bytes) -> bytes:
        self.send(packet)
        return await self.answer()

    def send(self, packet: bytes) -> None:
        self._writer.write(b"$" + packet + b"#%02x" % (sum(packet) % 256))

    def interrupt(self) -> None:
        self._writer.write(b"\x03")

    async def answer(self) -> bytes:
        """The next answer, but for texts, which told keeps."""
        async with asyncio.timeout(PATIENCE):
            while True:
                await self._reader.readuntil(b"$")
                data = (await self._reader.readuntil(b"#"))[:-1]
                assert int(await self._reader.readexactly(2), 16) == sum(data) % 256
                if data[:1] != b"O" or data == b"OK":
                    return data
                self.told += bytes.fromhex(data[1:].decode()).decode()

    async def monitor(self, command: str) -> str:
        return bytes.fromhex(
            (await self.ask(b"qRcmd," + command.encode().hex().encode())).decode()
        ).decode()

    async def pc(self) -> int:
        return int.from_bytes(bytes.fromhex((await self.ask(b"pf")).decode()), "little")


@asynccontextmanager
async def debugging(game: RecordedGame) -> AsyncIterator[Gdb]:
    debugger, reason = await Debugger.stop(cast(Probe, game), PROGRAM, Helper(game))
    ready: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    serving = asyncio.create_task(gdb_server.serve(debugger, reason, 0, ready.set_result))
    reader, writer = await asyncio.open_connection("127.0.0.1", await ready)
    try:
        yield Gdb(reader, writer)
    finally:
        writer.close()
        async with asyncio.timeout(PATIENCE):
            await serving


async def test_tells_gdb_what_it_can_do() -> None:
    async with debugging(RecordedGame(IMAGE)) as gdb:
        features = (await gdb.ask(b"qSupported:multiprocess+;xmlRegisters=i386")).split(b";")
        assert {b"ReverseStep+", b"ReverseContinue+", b"qXfer:features:read+"} <= {*features}
        assert await gdb.ask(b"?") == INTERRUPTED
        assert await gdb.ask(b"vMustReplyEmpty") == b""
        assert await gdb.ask(b"QStartNoAckMode") == b"OK"
        assert await gdb.ask(b"qAttached") == b"1"
        first = await gdb.ask(b"qXfer:features:read:target.xml:0,100")
        rest = await gdb.ask(b"qXfer:features:read:target.xml:100,1000")
        assert (first[:1], rest[:1]) == (b"m", b"l")
        assert (first[1:] + rest[1:]).endswith(b"</target>")


async def test_goes_forwards_and_backwards() -> None:
    places = {name: address(name) for name in ("depth", "add")}
    async with debugging(RecordedGame(IMAGE)) as gdb:
        for place in places.values():
            assert await gdb.ask(b"Z0,%x,4" % place) == b"OK"
        assert await gdb.ask(b"vCont;c:p1.-1") == STOPPED
        assert await gdb.pc() == places["depth"]
        assert await gdb.ask(b"z0,%x,4" % places["depth"]) == b"OK"
        assert await gdb.ask(b"c") == STOPPED
        assert await gdb.pc() == places["add"]
        assert await gdb.ask(b"vCont;s:1") == STOPPED
        assert await gdb.pc() == places["add"] + 4
        assert await gdb.ask(b"bs") == STOPPED
        assert await gdb.pc() == places["add"]
        assert await gdb.ask(b"vCont;r%x,%x:1" % (places["add"], places["add"] + 8)) == STOPPED
        assert await gdb.pc() == places["add"] + 8
        assert await gdb.ask(b"bc") == STOPPED
        assert await gdb.pc() == places["add"]
        assert await gdb.ask(b"bc") == b"T05replaylog:begin;thread:1;"


async def test_shows_and_changes_registers_and_memory() -> None:
    game = RecordedGame(IMAGE)
    async with debugging(game) as gdb:
        await gdb.ask(b"Z1,%x,4" % address("add"))
        await gdb.ask(b"c")
        registers = bytes.fromhex((await gdb.ask(b"g")).decode())
        assert len(registers) == 17 * 4 + 16 * 8 + 4
        where, value = struct.unpack_from("<II", registers)
        assert where == address("total")
        assert await gdb.ask(b"p1") == struct.pack("<I", value).hex().encode()
        assert await gdb.ask(b"P1=e8030000") == b"OK"
        assert await gdb.ask(b"p1") == b"e8030000"
        changed = bytearray(registers)
        changed[4:8] = struct.pack("<I", 3)
        assert await gdb.ask(b"G" + changed.hex().encode()) == b"OK"
        assert await gdb.ask(b"p1") == b"03000000"
        assert (await gdb.ask(b"Pf=00001000")).startswith(b"E.")

        assert await gdb.ask(b"M%x,4:78563412" % where) == b"OK"
        assert await gdb.ask(b"m%x,4" % where) == b"78563412"
        assert await gdb.ask(b"X%x,4:}\x03}\x04}\x5d*" % where) == b"OK"
        assert game.read(where, 4) == b"#$}*"
        code = IMAGE.read_bytes(address("add"), 8)
        assert await gdb.ask(b"m%x,8" % address("add")) == code.hex().encode()


async def test_refuses_a_breakpoint_where_the_game_cannot_stop() -> None:
    async with debugging(RecordedGame(IMAGE)) as gdb:
        assert (await gdb.ask(b"Z0,%x,4" % address("frames"))).startswith(b"E.")
        assert await gdb.ask(b"Z3,%x,4" % address("frames")) == b""


async def test_tells_gdb_which_memory_changed() -> None:
    where = address("frames")
    async with debugging(RecordedGame(IMAGE)) as gdb:
        assert await gdb.ask(b"Z2,%x,4" % where) == b"OK"
        for there, once_more, change in (
            (b"c", b"vCont;s", (b"00000000", b"01000000")),
            (b"c", b"vCont;s", (b"01000000", b"02000000")),
            (b"bc", b"bs", (b"02000000", b"01000000")),
            (b"s", b"s", (b"01000000", b"02000000")),
        ):
            assert await gdb.ask(there) == b"T05watch:%x;thread:1;" % where
            assert await gdb.ask(b"m%x,4" % where) == change[0]
            assert await gdb.ask(b"z2,%x,4" % where) == b"OK"
            assert await gdb.ask(once_more) == STOPPED
            assert await gdb.ask(b"m%x,4" % where) == change[1]
            assert await gdb.ask(b"Z2,%x,4" % where) == b"OK"
        assert await gdb.ask(b"z2,%x,4" % where) == b"OK"
        assert (await gdb.ask(b"Z2,%x,1000" % where)).startswith(b"E.")


async def test_stops_a_running_game_when_gdb_interrupts_it() -> None:
    async with debugging(RecordedGame(IMAGE)) as gdb:
        gdb.send(b"c")
        await asyncio.sleep(0.01)
        gdb.interrupt()
        assert await gdb.answer() == INTERRUPTED


async def test_tells_how_the_game_crashed() -> None:
    game = RecordedGame(IMAGE, crash_at=3)
    async with debugging(game) as gdb:
        assert await gdb.ask(b"c") == b"T06thread:1;"
        assert gdb.told == "abort() called\n"
        assert await gdb.ask(b"bs") == STOPPED


async def test_takes_the_game_to_a_frame_that_monitor_names() -> None:
    game = RecordedGame(IMAGE)
    async with debugging(game) as gdb:
        await gdb.ask(b"Z0,%x,4" % address("choose"))
        for _ in range(6):
            await gdb.ask(b"c")
        assert (await gdb.monitor("frame")).startswith("frame 5, recorded from 0 to 5\n")
        assert (await gdb.monitor("back 2")).startswith("frame 3, recorded")
        assert (await gdb.monitor("frame 1")).startswith("frame 1, recorded")
        assert game.word("frames") == 1
        assert "monitor frame NUMBER" in await gdb.monitor("help")


async def leaves(gdb: Gdb) -> None:
    assert await gdb.ask(b"D") == b"OK"


async def vanishes(gdb: Gdb) -> None:
    gdb.send(b"c")


@pytest.mark.parametrize("ends", [leaves, vanishes])
async def test_the_game_runs_on_once_gdb_is_gone(ends: Callable[[Gdb], Awaitable[None]]) -> None:
    game = RecordedGame(IMAGE)
    async with debugging(game) as gdb:
        await gdb.ask(b"Z0,%x,4" % address("choose"))
        await gdb.ask(b"c")
        await ends(gdb)
    assert game.read(IMAGE.code.address, len(IMAGE.code.data)) == IMAGE.code.data
    assert await game.runs_freely()
