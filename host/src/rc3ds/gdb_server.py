"""Lets GDB, and the editors that use it, debug the game that runs on a console: forwards, and
backwards through what was recorded.

It speaks the remote serial protocol of GDB on this host, and has a Debugger do the work.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import signal
import struct
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace

from rc3ds.connection import RemoteError
from rc3ds.debugger import Debugger, Reason
from rc3ds.program import DebuggerError
from rc3ds.protocol.messages import AddressRange, CrashKind
from rc3ds.stopping import Registers

DEFAULT_PORT = 3333
_MOST_PACKET = 0x4000
_INTERRUPT = b"\x03"
_CORE_NAMES = (*(f"r{index}" for index in range(13)), "sp", "lr", "pc")
_CPSR, _FIRST_DOUBLE, _FPSCR = 16, 17, 33
_PC, _SP = 15, 13
_DOUBLES = 16
_TARGET = (
    '<?xml version="1.0"?><!DOCTYPE target SYSTEM "gdb-target.dtd"><target version="1.0">'
    '<architecture>armv6k</architecture><feature name="org.gnu.gdb.arm.core">'
    + "".join(
        f'<reg name="{name}" bitsize="32"'
        + (' type="data_ptr"' if name == "sp" else ' type="code_ptr"' if name == "pc" else "")
        + "/>"
        for name in _CORE_NAMES
    )
    + '<reg name="cpsr" bitsize="32"/></feature><feature name="org.gnu.gdb.arm.vfp">'
    + "".join(
        f'<reg name="d{index}" bitsize="64" type="ieee_double"/>' for index in range(_DOUBLES)
    )
    + '<reg name="fpscr" bitsize="32" type="int" group="float"/></feature></target>'
)
_FEATURES = (
    f"PacketSize={_MOST_PACKET:x};qXfer:features:read+;ReverseStep+;ReverseContinue+;"
    "vContSupported+;QStartNoAckMode+"
)
_SIGNALS = {
    CrashKind.ABORT: signal.SIGABRT,
    CrashKind.ASSERTION: signal.SIGABRT,
    CrashKind.UNDEFINED_INSTRUCTION: signal.SIGILL,
    CrashKind.VFP: signal.SIGFPE,
}
_HELP = (
    "monitor frame          tell the frame the game is in, and those recorded\n"
    "monitor frame NUMBER   take the game to the start of a recorded frame\n"
    "monitor back NUMBER    take the game back so many frames\n"
)


class GdbServer:
    """Serves one GDB, at the other end of a pair of streams."""

    def __init__(
        self,
        debugger: Debugger,
        reason: Reason,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._debugger = debugger
        self._reason = reason
        self._reader = reader
        self._writer = writer
        self._acknowledges = True
        self._ended = False
        self._packets: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._answers: Mapping[bytes, Callable[[bytes], Awaitable[bytes]]] = {
            b"?": self._why_it_stopped,
            b"g": self._read_registers,
            b"G": self._write_registers,
            b"p": self._read_register,
            b"P": self._write_register,
            b"m": self._read_memory,
            b"M": self._write_memory,
            b"X": self._write_memory,
            b"Z": self._add_breakpoint,
            b"z": self._drop_breakpoint,
            b"c": self._go_on,
            b"s": self._step,
            b"b": self._go_back,
            b"v": self._go_on_as_told,
            b"q": self._query,
            b"Q": self._set,
            b"H": self._accept,
            b"T": self._accept,
            b"D": self._detach,
            b"k": self._detach,
        }

    async def serve(self) -> None:
        """Answers until GDB leaves."""
        listening = asyncio.create_task(self._listen())
        try:
            while not self._ended and (packet := await self._packets.get()) is not None:
                await self._send(await self._answer(packet))
        finally:
            listening.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listening

    async def _listen(self) -> None:
        """Takes packets apart, and lets an interrupt through while the game runs."""
        try:
            while start := await self._reader.read(1):
                if start == _INTERRUPT:
                    self._debugger.interrupt()
                elif start == b"$":
                    data = (await self._reader.readuntil(b"#"))[:-1]
                    await self._reader.readexactly(2)
                    if self._acknowledges:
                        self._writer.write(b"+")
                    self._packets.put_nowait(re.sub(rb"}(.)", _unescaped, data, flags=re.S))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._debugger.interrupt()
            self._packets.put_nowait(None)

    async def _send(self, answer: bytes) -> None:
        data = re.sub(rb"[#$}*]", lambda found: b"}" + bytes([found[0][0] ^ 0x20]), answer)
        self._writer.write(b"$" + data + b"#%02x" % (sum(data) % 256))
        with contextlib.suppress(ConnectionError):
            await self._writer.drain()

    async def _answer(self, packet: bytes) -> bytes:
        answer = self._answers.get(packet[:1])
        if answer is None:
            return b""
        try:
            return await answer(packet[1:])
        except (DebuggerError, RemoteError, ValueError, struct.error) as error:
            if packet[:1] in b"csbv":
                await self._tell(f"rc3ds: {error}\n")
                return b"T05thread:1;"
            return b"E.%s" % str(error).encode()

    async def _tell(self, text: str) -> None:
        """Shows a text in GDB while the game runs."""
        await self._send(b"O" + text.encode().hex().encode())

    async def _accept(self, _packet: bytes) -> bytes:
        return b"OK"

    async def _why_it_stopped(self, _packet: bytes) -> bytes:
        return self._stop_reply()

    def _stop_reply(self) -> bytes:
        crash = self._debugger.crash
        if crash is not None:
            number = int(_SIGNALS.get(crash.kind, signal.SIGSEGV))
        elif self._reason is Reason.INTERRUPTED:
            number = int(signal.SIGINT)
        else:
            number = int(signal.SIGTRAP)
        history = "replaylog:begin;" if self._reason is Reason.BEGINNING else ""
        return f"T{number:02x}{history}thread:1;".encode()

    async def _run(self, what: Awaitable[Reason], undo: Callable[[], Awaitable[Reason]]) -> bytes:
        """Has the game go somewhere. An ARM processor tells of a change before the instruction
        that makes it, so GDB always goes one further to see it: undo leaves that to it."""
        self._reason = await what
        change = self._debugger.change
        if self._reason is Reason.CHANGE and change is not None:
            self._reason = await undo()
            return f"T{int(signal.SIGTRAP):02x}watch:{change.watched.address:x};thread:1;".encode()
        crash = self._debugger.crash
        if crash is not None and crash.message:
            await self._tell(f"{crash.message}\n")
        return self._stop_reply()

    async def _run_on(self, what: Awaitable[Reason]) -> bytes:
        return await self._run(what, self._debugger.step_back)

    async def _go_on(self, _packet: bytes) -> bytes:
        return await self._run_on(self._debugger.go_on())

    async def _step(self, _packet: bytes) -> bytes:
        return await self._run_on(self._debugger.step())

    async def _go_back(self, packet: bytes) -> bytes:
        ways = {b"c": self._debugger.go_back, b"s": self._debugger.step_back}
        way = ways.get(packet)
        return b"" if way is None else await self._run(way(), self._debugger.step)

    async def _go_on_as_told(self, packet: bytes) -> bytes:
        if packet == b"Cont?":
            return b"vCont;c;C;s;S;r"
        if not packet.startswith(b"Cont;"):
            return b""
        action = packet[5:].split(b";")[0].split(b":")[0]
        if action[:1] == b"r":
            start, end = (int(part, 16) for part in action[1:].split(b","))
            return await self._run_on(self._debugger.step_out_of(start, end))
        return await (self._step if action[:1] in b"sS" else self._go_on)(b"")

    async def _read_registers(self, _packet: bytes) -> bytes:
        return _packed(self._debugger.registers).hex().encode()

    async def _read_register(self, packet: bytes) -> bytes:
        data = _packed(self._debugger.registers)
        start, end = _whereabouts(int(packet, 16))
        return data[start:end].hex().encode() or b"E01"

    async def _write_registers(self, packet: bytes) -> bytes:
        await self._change(bytes.fromhex(packet.decode()))
        return b"OK"

    async def _write_register(self, packet: bytes) -> bytes:
        number, _, value = packet.partition(b"=")
        data = bytearray(_packed(self._debugger.registers))
        start, end = _whereabouts(int(number, 16))
        data[start:end] = bytes.fromhex(value.decode())
        await self._change(bytes(data))
        return b"OK"

    async def _change(self, data: bytes) -> None:
        now, wanted = self._debugger.registers, _unpacked(data)
        if any(wanted.core[index] != now.core[index] for index in (_SP, _PC)):
            raise DebuggerError("the game goes on from where it is: sp and pc cannot change")
        await self._debugger.write_registers(wanted)

    async def _read_memory(self, packet: bytes) -> bytes:
        address, size = (int(part, 16) for part in packet.split(b","))
        return (await self._debugger.read_memory(address, size)).hex().encode()

    async def _write_memory(self, packet: bytes) -> bytes:
        place, _, data = packet.partition(b":")
        address, size = (int(part, 16) for part in place.split(b","))
        content = data if len(data) == size else bytes.fromhex(data.decode())
        if content:
            await self._debugger.write_memory(address, content)
        return b"OK"

    async def _add_breakpoint(self, packet: bytes) -> bytes:
        kind, address, size = packet.split(b",")[:3]
        if kind == b"2":
            self._debugger.watch(AddressRange(int(address, 16), int(size, 16)))
            return b"OK"
        if kind not in (b"0", b"1"):
            return b""
        if not self._debugger.program.can_stop_at(int(address, 16)):
            return b"E.the game cannot stop there"
        self._debugger.breakpoints.add(int(address, 16))
        return b"OK"

    async def _drop_breakpoint(self, packet: bytes) -> bytes:
        kind, address, size = packet.split(b",")[:3]
        if kind == b"2":
            self._debugger.watched.remove(AddressRange(int(address, 16), int(size, 16)))
            return b"OK"
        if kind not in (b"0", b"1"):
            return b""
        self._debugger.breakpoints.discard(int(address, 16))
        return b"OK"

    async def _query(self, packet: bytes) -> bytes:
        name, _, rest = packet.partition(b":")
        if name == b"Xfer":
            what, _, part = rest.rpartition(b":")
            if what != b"features:read:target.xml":
                return b""
            start, size = (int(each, 16) for each in part.split(b","))
            text = _TARGET[start : start + size]
            return (b"m" if start + size < len(_TARGET) else b"l") + text.encode()
        if packet.startswith(b"Rcmd,"):
            shown = await self._command(bytes.fromhex(packet[5:].decode()).decode())
            return shown.encode().hex().encode() or b"OK"
        return {
            b"Supported": _FEATURES.encode(),
            b"Attached": b"1",
            b"C": b"QC1",
            b"fThreadInfo": b"m1",
            b"sThreadInfo": b"l",
        }.get(name, b"")

    async def _command(self, text: str) -> str:
        """What monitor does."""
        name, *numbers = text.split()
        if name not in ("frame", "back") or not all(each.isdecimal() for each in numbers):
            return _HELP
        debugger = self._debugger
        if numbers:
            wanted = int(numbers[0])
            now = debugger.position.frame
            self._reason = await debugger.go_to_frame(wanted if name == "frame" else now - wanted)
        first, last = await debugger.recorded()
        return f"frame {debugger.position.frame}, recorded from {first} to {last}\n" + (
            "use flushregs to have GDB look at the game again\n" if numbers else ""
        )

    async def _set(self, packet: bytes) -> bytes:
        if packet != b"StartNoAckMode":
            return b""
        self._acknowledges = False
        return b"OK"

    async def _detach(self, _packet: bytes) -> bytes:
        self._ended = True
        return b"OK"


def _unescaped(found: re.Match[bytes]) -> bytes:
    return bytes([found[1][0] ^ 0x20])


def _packed(registers: Registers) -> bytes:
    core = struct.pack("<17I", *registers.core)
    return core + registers.doubles + struct.pack("<I", registers.fpscr)


def _unpacked(data: bytes) -> Registers:
    *core, doubles, fpscr = struct.unpack("<17I128sI", data)
    return replace(Registers(tuple(core)), doubles=doubles, fpscr=fpscr)


def _whereabouts(number: int) -> tuple[int, int]:
    """Where the packed registers have one."""
    if number < _FIRST_DOUBLE:
        return 4 * number, 4 * number + 4
    if number < _FPSCR:
        start = 4 * _FIRST_DOUBLE + 8 * (number - _FIRST_DOUBLE)
        return start, start + 8
    start = 4 * _FIRST_DOUBLE + 8 * _DOUBLES
    return start + 4 * (number - _FPSCR), start + 4 * (number - _FPSCR) + 4


async def serve(
    debugger: Debugger, reason: Reason, port: int, ready: Callable[[int], None]
) -> None:
    """Serves the first GDB that connects, until it leaves; then lets the game run on. ready
    is told the port, which is a free one if port is 0."""
    left = asyncio.get_running_loop().create_future()

    async def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if left.done() or taken.is_set():
            writer.close()
            return
        taken.set()
        try:
            await GdbServer(debugger, reason, reader, writer).serve()
            left.set_result(None)
        except Exception as error:
            left.set_exception(error)
        finally:
            writer.close()

    taken = asyncio.Event()
    server = await asyncio.start_server(connected, "127.0.0.1", port)
    async with server:
        ready(server.sockets[0].getsockname()[1])
        try:
            await left
        finally:
            await debugger.detach()
