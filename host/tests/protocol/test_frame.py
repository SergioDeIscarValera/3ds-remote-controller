import pytest
from hypothesis import given
from hypothesis import strategies as st

from rc3ds.protocol.errors import (
    BadFlagsError,
    BadMagicError,
    PayloadTooLargeError,
    ProtocolError,
    UnsupportedVersionError,
)
from rc3ds.protocol.frame import (
    HEADER_SIZE,
    MAX_PAYLOAD,
    MAX_WIRE_PAYLOAD,
    FrameHeader,
    FrameKind,
)

GOLDEN_RESPONSE = bytes.fromhex("52433344 01 05 3412 efbeadde 00000100")
GOLDEN_HEADER = FrameHeader(
    kind=FrameKind.RESPONSE,
    type=0x1234,
    request_id=0xDEADBEEF,
    payload_length=MAX_PAYLOAD,
    more_follows=True,
)

headers = st.builds(
    FrameHeader,
    kind=st.sampled_from(FrameKind),
    type=st.integers(0, 0xFFFF),
    request_id=st.integers(0, 0xFFFFFFFF),
    payload_length=st.integers(0, MAX_PAYLOAD),
    more_follows=st.booleans(),
)


def golden_with(offset: int, value: int) -> bytes:
    data = bytearray(GOLDEN_RESPONSE)
    data[offset] = value
    return bytes(data)


def test_header_is_sixteen_bytes() -> None:
    assert HEADER_SIZE == 16


def test_encodes_the_golden_bytes() -> None:
    assert GOLDEN_HEADER.encode() == GOLDEN_RESPONSE


def test_decodes_the_golden_bytes() -> None:
    assert FrameHeader.decode(GOLDEN_RESPONSE) == GOLDEN_HEADER


@given(headers)
def test_any_header_round_trips(header: FrameHeader) -> None:
    assert FrameHeader.decode(header.encode()) == header


@given(st.binary(min_size=HEADER_SIZE, max_size=HEADER_SIZE))
def test_arbitrary_bytes_decode_exactly_or_are_rejected(data: bytes) -> None:
    try:
        header = FrameHeader.decode(data)
    except ProtocolError:
        return
    assert header.encode() == data


@pytest.mark.parametrize(
    ("offset", "value", "error"),
    [
        (0, ord("X"), BadMagicError),
        (3, ord("d"), BadMagicError),
        (4, 0, UnsupportedVersionError),
        (4, 2, UnsupportedVersionError),
        (5, 0x08, BadFlagsError),
        (5, 0x80, BadFlagsError),
        (5, 0x03, BadFlagsError),
        (12, 0x11, PayloadTooLargeError),
        (15, 0xFF, PayloadTooLargeError),
    ],
)
def test_rejects_invalid_headers(offset: int, value: int, error: type[ProtocolError]) -> None:
    with pytest.raises(error):
        FrameHeader.decode(golden_with(offset, value))


def test_a_sealed_message_of_the_largest_size_fits() -> None:
    header = FrameHeader.decode(golden_with(12, 0x10))
    assert header.payload_length == MAX_WIRE_PAYLOAD == MAX_PAYLOAD + 16


@pytest.mark.parametrize(
    ("message_type", "request_id", "payload_length"),
    [
        (0x10000, 1, 0),
        (-1, 1, 0),
        (1, 0x100000000, 0),
        (1, 1, MAX_WIRE_PAYLOAD + 1),
    ],
)
def test_refuses_to_build_a_header_that_cannot_be_encoded(
    message_type: int, request_id: int, payload_length: int
) -> None:
    with pytest.raises(ValueError, match=r"fit|exceeds"):
        FrameHeader(FrameKind.REQUEST, message_type, request_id, payload_length)
