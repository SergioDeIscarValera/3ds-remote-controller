import pytest
from hypothesis import given
from hypothesis import strategies as st

from rc3ds.discovery import Console, parse
from rc3ds.protocol.frame import HEADER_SIZE, FrameHeader, FrameKind
from rc3ds.protocol.messages import DiscoverResponse, PingResponse, Role

CARD = DiscoverResponse(
    role=Role.AGENT, build=95, title_id=0x000400000F3D5A00, port=33300, name="Sergio"
)
ADDRESS = "192.168.1.64"
ROLE_OFFSET = HEADER_SIZE


def datagram(
    kind: FrameKind = FrameKind.EVENT,
    message_type: int = DiscoverResponse.TYPE,
    payload: bytes = CARD.encode(),
) -> bytes:
    return FrameHeader(kind, message_type, 0, len(payload)).encode() + payload


@pytest.mark.parametrize("kind", [FrameKind.RESPONSE, FrameKind.EVENT])
def test_reads_replies_and_announcements(kind: FrameKind) -> None:
    assert parse(datagram(kind), ADDRESS) == Console(
        ADDRESS, 33300, Role.AGENT, 95, 0x000400000F3D5A00, "Sergio"
    )


def test_ignores_a_query() -> None:
    assert parse(datagram(FrameKind.REQUEST, payload=b""), ADDRESS) is None


def test_ignores_other_message_types() -> None:
    payload = PingResponse(token=1).encode()
    assert parse(datagram(message_type=PingResponse.TYPE, payload=payload), ADDRESS) is None


def test_ignores_a_length_that_disagrees_with_the_datagram() -> None:
    assert parse(datagram() + b"x", ADDRESS) is None
    assert parse(datagram()[:-1], ADDRESS) is None


def test_ignores_a_role_it_does_not_know() -> None:
    corrupted = bytearray(datagram())
    corrupted[ROLE_OFFSET] = 0xFF
    assert parse(bytes(corrupted), ADDRESS) is None


@given(st.binary(max_size=128))
def test_never_raises(data: bytes) -> None:
    parse(data, ADDRESS)
