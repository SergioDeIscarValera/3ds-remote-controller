from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Callable, Iterable
from itertools import count
from types import TracebackType
from typing import Protocol, Self, TypeVar

from rc3ds import radio
from rc3ds.protocol.codec import Message
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.frame import HEADER_SIZE, TAG_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import ErrorCode, ErrorResponse, HelloRequest, HelloResponse

ResponseT = TypeVar("ResponseT", bound=Message)

_REQUEST_ID_MODULUS = 2**32
REPLY_TIMEOUT = 10.0
CHUNKS_IN_FLIGHT = 4
_Reply = tuple[FrameHeader, bytes]


MEANINGS = {
    0x086044D2: "the SD card is full",
    0xC82044BE: "something is there with that name",
    0xC8804478: "nothing is there with that name",
    0xC92044FA: "a directory is there, or the file is in use",
    0xE0E046BF: "the path is too long",
}
"""What the results of the console's FS service say."""


class RemoteError(Exception):
    """The device understood the frame and refused the request."""

    def __init__(self, code: ErrorCode, detail: str, platform_result: int = 0) -> None:
        meaning = f"{MEANINGS[platform_result]}, " if platform_result in MEANINGS else ""
        result = f" ({meaning}0x{platform_result:08X})" if platform_result else ""
        super().__init__(f"{code.name.lower()}: {detail}{result}")
        self.code = code
        self.detail = detail
        self.platform_result = platform_result


class ConnectionLostError(Exception):
    """The connection ended before the device answered."""


class FrameSealer(Protocol):
    """Seals the payloads a connection sends and opens those it receives, in order."""

    def seal(self, header: bytes, payload: bytes) -> bytes: ...

    def open(self, header: bytes, sealed: bytes) -> bytes: ...


class Doorkeeper(Protocol):
    """Sees what a connection is about to ask of the device, and when it ends."""

    def pass_through(self, message: Message) -> None: ...

    def leave(self) -> None: ...


class Connection:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer: tuple[str, int] | None = None,
    ) -> None:
        """The peer is the console, when another program is between."""
        self._reader = reader
        self._writer = writer
        self._borrowed = peer is not None
        self._peer = peer or writer.get_extra_info("peername")[:2]
        self._request_ids = count(1)
        self._pending: dict[int, asyncio.Future[_Reply]] = {}
        self._forwarded = 0
        """How many requests of other programs wait for their reply."""
        self._end_reason: Exception = ConnectionLostError("connection closed")
        self._sealer: FrameSealer | None = None
        self._doorkeeper: Doorkeeper | None = None
        self.greeting: HelloResponse | None = None
        """The reply to the last hello, which says whether the agent or a game's probe serves."""
        self.picture = asyncio.Lock()
        """Held while a picture is asked for and read: the device keeps the rest of only one."""
        self._receiving = asyncio.create_task(self._receive_until_closed())

    @classmethod
    async def open(cls, host: str, port: int, *, timeout: float = 5.0) -> Self:
        try:
            async with asyncio.timeout(timeout):
                reader, writer = await asyncio.open_connection(host, port)
        except TimeoutError:
            raise TimeoutError(f"{host} did not accept a connection within {timeout:g} s") from None
        connection = cls(reader, writer)
        connection._keep_the_radio_awake()
        return connection

    def _keep_the_radio_awake(self) -> None:
        keeping = asyncio.create_task(radio.keep_awake(self.peer_address))
        self._receiving.add_done_callback(lambda _: keeping.cancel())

    @property
    def peer_address(self) -> str:
        return self._peer[0]

    @property
    def peer_port(self) -> int:
        return self._peer[1]

    @property
    def borrowed(self) -> bool:
        """Whether it leads to the device through another program's connection."""
        return self._borrowed

    async def wait_closed(self, timeout: float) -> None:
        """Waits until the device ends the connection, as the agent does before it restarts."""
        address = self.peer_address
        try:
            async with asyncio.timeout(timeout):
                await asyncio.shield(self._receiving)
        except TimeoutError:
            raise TimeoutError(f"{address} kept the connection open for {timeout:g} s") from None

    @property
    def sealed(self) -> bool:
        return self._sealer is not None

    def seal_with(self, sealer: FrameSealer) -> None:
        """Seals every frame from now on; call it once the session's last plain reply came."""
        self._sealer = sealer

    def mind(self, doorkeeper: Doorkeeper) -> None:
        """Asks it before every request from now on."""
        self._doorkeeper = doorkeeper

    async def hello(self, client: str) -> HelloResponse:
        """Says who is calling and learns whether the agent or a game's probe answers."""
        self.greeting = await self.request(HelloRequest(client), HelloResponse)
        return self.greeting

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        if self._doorkeeper is not None:
            self._doorkeeper.leave()
            self._doorkeeper = None
        self._receiving.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._receiving
        self._writer.close()
        with contextlib.suppress(OSError):
            await self._writer.wait_closed()

    def post(
        self, message: Message, response_type: type[ResponseT], *, timeout: float | None = None
    ) -> asyncio.Task[ResponseT]:
        """Writes the request now and returns a task for its reply.

        Requests posted one after another reach the device in that order, so several
        can be in flight at once.
        """
        if self._doorkeeper is not None:
            self._doorkeeper.pass_through(message)
        reply = self._send(message.TYPE, message.encode())
        waiting = asyncio.create_task(
            self._await_reply(
                message, response_type, reply, REPLY_TIMEOUT if timeout is None else timeout
            )
        )
        waiting.add_done_callback(lambda _: reply.cancel())
        return waiting

    async def forward(self, request_type: int, payload: bytes) -> tuple[int, bytes]:
        """Has the device answer a request that is encoded already, and gives the type of the
        reply with its payload."""
        reply = self._send(request_type, payload)
        self._forwarded += 1
        try:
            header, answer = await reply
        finally:
            self._forwarded -= 1
        return header.type, answer

    def _send(self, request_type: int, payload: bytes) -> asyncio.Future[_Reply]:
        if self._receiving.done():
            raise self._end_reason
        request_id = next(self._request_ids) % _REQUEST_ID_MODULUS
        reply: asyncio.Future[_Reply] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = reply
        reply.add_done_callback(lambda _: self._pending.pop(request_id, None))
        overhead = TAG_SIZE if self._sealer is not None else 0
        header = FrameHeader(FrameKind.REQUEST, request_type, request_id, len(payload) + overhead)
        encoded = header.encode()
        if self._sealer is not None:
            payload = self._sealer.seal(encoded, payload)
        self._writer.write(encoded + payload)
        return reply

    async def request(
        self, message: Message, response_type: type[ResponseT], *, timeout: float | None = None
    ) -> ResponseT:
        return await self.post(message, response_type, timeout=timeout)

    async def pipeline(
        self,
        requests: Iterable[Message],
        reply_type: type[ResponseT],
        on_reply: Callable[[ResponseT], None],
        *,
        timeout: float | None = None,
    ) -> None:
        """Keeps CHUNKS_IN_FLIGHT requests outstanding and hands replies over in order."""
        in_flight: deque[asyncio.Task[ResponseT]] = deque()
        try:
            for request in requests:
                in_flight.append(self.post(request, reply_type, timeout=timeout))
                if len(in_flight) == CHUNKS_IN_FLIGHT:
                    on_reply(await in_flight.popleft())
            while in_flight:
                on_reply(await in_flight.popleft())
        finally:
            for unconfirmed in in_flight:
                unconfirmed.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)

    async def _await_reply(
        self,
        message: Message,
        response_type: type[ResponseT],
        reply: asyncio.Future[_Reply],
        timeout: float,
    ) -> ResponseT:
        try:
            await self._wait_for(reply, timeout)
        except TimeoutError:
            raise TimeoutError(
                f"no reply to {type(message).__name__} within {timeout:g} s: "
                "the device serves one client at a time and may be busy with another"
            ) from None
        except OSError as error:
            raise ConnectionLostError("the connection broke while sending") from error
        return _decode_reply(message, response_type, *reply.result())

    async def _wait_for(self, reply: asyncio.Future[_Reply], timeout: float) -> None:
        """What another program asked for may keep the device busy for longer than that."""
        while True:
            try:
                async with asyncio.timeout(timeout):
                    await self._writer.drain()
                    await asyncio.shield(reply)
                return
            except TimeoutError:
                if self._forwarded == 0:
                    raise

    async def _receive_until_closed(self) -> None:
        try:
            while True:
                encoded = await self._reader.readexactly(HEADER_SIZE)
                header = FrameHeader.decode(encoded)
                payload = await self._reader.readexactly(header.payload_length)
                if self._sealer is not None:
                    payload = self._sealer.open(encoded, payload)
                self._deliver(header, payload)
        except (asyncio.IncompleteReadError, OSError) as error:
            self._end_reason = self._end_reason_after(error)
        except ProtocolError as error:
            self._end_reason = error
        finally:
            self._fail_pending()
            # The device waits for this side to close before it exits, as the agent does to
            # launch a title; closing now spares it that wait.
            self._writer.close()

    def _deliver(self, header: FrameHeader, payload: bytes) -> None:
        if header.kind is not FrameKind.RESPONSE:
            return
        reply = self._pending.get(header.request_id)
        if reply is not None and not reply.done():
            reply.set_result((header, payload))
        elif header.type == ErrorResponse.TYPE:
            self._end_reason = _remote_error(payload)

    def _end_reason_after(self, error: Exception) -> Exception:
        if isinstance(self._end_reason, RemoteError):
            return self._end_reason
        lost = ConnectionLostError("the device closed the connection")
        lost.__cause__ = error
        return lost

    def _fail_pending(self) -> None:
        for reply in self._pending.values():
            if not reply.done():
                reply.set_exception(self._end_reason)


def _remote_error(payload: bytes) -> RemoteError:
    error = ErrorResponse.decode(payload)
    return RemoteError(error.code, error.detail, error.platform_result)


def _decode_reply(
    request: Message, response_type: type[ResponseT], header: FrameHeader, payload: bytes
) -> ResponseT:
    if header.type == ErrorResponse.TYPE:
        raise _remote_error(payload)
    if header.type != request.TYPE:
        raise ProtocolError(f"reply of type {header.type} to a request of type {request.TYPE}")
    return response_type.decode(payload)
