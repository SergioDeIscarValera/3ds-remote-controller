import socket
from collections.abc import Iterator

import pytest

from rc3ds.protocol.codec import Message
from rc3ds.protocol.frame import HEADER_SIZE, PROTOCOL_VERSION, FrameHeader, FrameKind
from rc3ds.protocol.messages import (
    DiscoverRequest,
    DiscoverResponse,
    ErrorCode,
    ErrorResponse,
    HelloRequest,
    HelloResponse,
    PingRequest,
    Role,
)

UNKNOWN_TYPE = 999
VERSION_OFFSET = 4
SILENCE_SECONDS = 0.3


class Peer:
    def __init__(self, port: int) -> None:
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=5)

    def close(self) -> None:
        self._socket.close()

    def send(self, data: bytes) -> None:
        self._socket.sendall(data)

    def read_exactly(self, size: int) -> bytes:
        data = self._socket.recv(size, socket.MSG_WAITALL)
        assert len(data) == size, f"connection closed after {len(data)} of {size} bytes"
        return data

    def read_frame(self) -> tuple[FrameHeader, bytes]:
        header = FrameHeader.decode(self.read_exactly(HEADER_SIZE))
        return header, self.read_exactly(header.payload_length)

    def closed_by_the_other_side(self) -> bool:
        return self._socket.recv(1) == b""


def request_frame(request_id: int, message: Message) -> bytes:
    payload = message.encode()
    return FrameHeader(FrameKind.REQUEST, message.TYPE, request_id, len(payload)).encode() + payload


@pytest.fixture
def peer(simulator_port: int) -> Iterator[Peer]:
    connection = Peer(simulator_port)
    yield connection
    connection.close()


def test_hello_identifies_the_simulator_as_an_agent(peer: Peer) -> None:
    peer.send(request_frame(1, HelloRequest(client="test")))

    header, payload = peer.read_frame()

    assert (header.kind, header.type, header.request_id) == (FrameKind.RESPONSE, 1, 1)
    assert HelloResponse.decode(payload).role is Role.AGENT


def test_a_ping_before_a_session_is_refused_as_not_paired(peer: Peer) -> None:
    peer.send(request_frame(7, PingRequest(token=0xCAFEF00D)))

    header, payload = peer.read_frame()

    assert (header.type, header.request_id) == (ErrorResponse.TYPE, 7)
    assert ErrorResponse.decode(payload).code is ErrorCode.NOT_PAIRED


def test_requests_sent_together_are_answered_in_order(peer: Peer) -> None:
    peer.send(b"".join(request_frame(index, HelloRequest(client="test")) for index in range(50)))

    for index in range(50):
        header, payload = peer.read_frame()
        assert header.request_id == index
        assert HelloResponse.decode(payload).role is Role.AGENT


def test_a_request_may_arrive_one_byte_at_a_time(peer: Peer) -> None:
    for byte in request_frame(3, HelloRequest(client="test")):
        peer.send(bytes([byte]))

    header, payload = peer.read_frame()

    assert header.request_id == 3
    assert HelloResponse.decode(payload).role is Role.AGENT


def test_an_unknown_type_before_a_session_is_refused_and_the_connection_survives(
    peer: Peer,
) -> None:
    peer.send(FrameHeader(FrameKind.REQUEST, UNKNOWN_TYPE, 9, 0).encode())
    peer.send(request_frame(10, HelloRequest(client="test")))

    header, payload = peer.read_frame()
    assert (header.type, header.request_id) == (ErrorResponse.TYPE, 9)
    assert ErrorResponse.decode(payload).code is ErrorCode.NOT_PAIRED
    header, _ = peer.read_frame()
    assert header.request_id == 10


def test_a_malformed_payload_is_reported(peer: Peer) -> None:
    peer.send(FrameHeader(FrameKind.REQUEST, HelloRequest.TYPE, 4, 3).encode() + b"\x01\x02\x03")

    header, payload = peer.read_frame()

    assert header.request_id == 4
    assert ErrorResponse.decode(payload).code is ErrorCode.MALFORMED_PAYLOAD


def test_bytes_that_are_not_the_protocol_close_the_connection(peer: Peer) -> None:
    peer.send(b"GET / HTTP/1.1\r\n\r\n")

    assert peer.closed_by_the_other_side()


def test_a_newer_protocol_version_is_reported_then_the_connection_closes(peer: Peer) -> None:
    frame = bytearray(request_frame(1, PingRequest(token=1)))
    frame[VERSION_OFFSET] = PROTOCOL_VERSION + 1
    peer.send(bytes(frame))

    header, payload = peer.read_frame()

    assert header.type == ErrorResponse.TYPE
    assert ErrorResponse.decode(payload).code is ErrorCode.UNSUPPORTED_VERSION
    assert peer.closed_by_the_other_side()


def test_a_new_client_is_served_after_the_previous_one_was_dropped(simulator_port: int) -> None:
    rejected = Peer(simulator_port)
    rejected.send(b"not the protocol")
    assert rejected.closed_by_the_other_side()
    rejected.close()

    accepted = Peer(simulator_port)
    accepted.send(request_frame(1, HelloRequest(client="test")))
    _, payload = accepted.read_frame()
    accepted.close()

    assert HelloResponse.decode(payload).role is Role.AGENT


def discover(port: int, datagram: bytes) -> bytes | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.settimeout(SILENCE_SECONDS)
        probe.sendto(datagram, ("127.0.0.1", port))
        try:
            return probe.recv(65536)
        except TimeoutError:
            return None


def test_a_discover_datagram_is_answered_with_the_address_card(simulator_port: int) -> None:
    reply = discover(simulator_port, request_frame(11, DiscoverRequest()))

    assert reply is not None
    header = FrameHeader.decode(reply[:HEADER_SIZE])
    assert (header.kind, header.type, header.request_id) == (FrameKind.RESPONSE, 3, 11)
    card = DiscoverResponse.decode(reply[HEADER_SIZE:])
    assert (card.role, card.port, card.name) == (Role.AGENT, simulator_port, "simulator")


def test_discovery_is_answered_while_a_client_is_connected(peer: Peer, simulator_port: int) -> None:
    assert discover(simulator_port, request_frame(1, DiscoverRequest())) is not None

    peer.send(request_frame(2, HelloRequest(client="test")))
    _, payload = peer.read_frame()
    assert HelloResponse.decode(payload).role is Role.AGENT


@pytest.mark.parametrize(
    "datagram",
    [
        b"",
        b"hello",
        request_frame(1, PingRequest(token=1)),
        request_frame(1, DiscoverRequest()) + b"x",
        FrameHeader(FrameKind.RESPONSE, DiscoverRequest.TYPE, 1, 0).encode(),
    ],
    ids=["empty", "text", "ping", "trailing-byte", "response"],
)
def test_other_datagrams_get_no_answer(simulator_port: int, datagram: bytes) -> None:
    assert discover(simulator_port, datagram) is None
    assert discover(simulator_port, request_frame(1, DiscoverRequest())) is not None
