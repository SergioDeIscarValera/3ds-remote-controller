import lz4.block
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rc3ds import lz4 as rc3ds_lz4
from rc3ds.protocol.errors import ProtocolError

runs_and_noise = st.lists(
    st.one_of(
        st.binary(max_size=64),
        st.builds(
            lambda byte, count: bytes([byte]) * count, st.integers(0, 255), st.integers(1, 600)
        ),
    ),
    max_size=40,
).map(b"".join)


def test_a_block_of_literals_only_is_those_bytes() -> None:
    assert rc3ds_lz4.decompress(b"\x50hello", 5) == b"hello"


def test_a_match_may_overlap_the_bytes_it_repeats() -> None:
    block = b"\x22ab\x02\x00" + b"\x00"

    assert rc3ds_lz4.decompress(block, 8) == b"abababab"


def test_lengths_of_fifteen_continue_in_the_following_bytes() -> None:
    literals = bytes(range(256)) + bytes(17)
    block = b"\xff" + bytes([255, 3]) + literals + b"\x01\x00" + bytes([255, 1]) + b"\x00"

    expected = literals + literals[-1:] * (15 + 255 + 1 + 4)
    assert rc3ds_lz4.decompress(block, len(expected)) == expected


@pytest.mark.parametrize(
    ("block", "size", "message"),
    [
        (b"", 0, "ends early"),
        (b"\x50hel", 5, "ends inside its literals"),
        (b"\x30abc\x01", 9, "ends inside an offset"),
        (b"\x30abc\x00\x00", 9, "offset of 0"),
        (b"\x30abc\x04\x00", 9, "offset of 4"),
        (b"\xf0", 20, "ends early"),
        (b"\x50hello", 4, "more than 4 bytes"),
        (b"\x50hello", 6, "held 5 bytes instead of 6"),
        (b"\x34abc\x01\x00\x00", 7, "more than 7 bytes"),
    ],
)
def test_a_malformed_block_is_refused(block: bytes, size: int, message: str) -> None:
    with pytest.raises(ProtocolError, match=message):
        rc3ds_lz4.decompress(block, size)


@given(runs_and_noise)
def test_blocks_from_the_reference_compressor_decode_back(data: bytes) -> None:
    block = lz4.block.compress(data, store_size=False)

    assert rc3ds_lz4.decompress(block, len(data)) == data


@given(runs_and_noise)
def test_blocks_from_the_high_compression_mode_decode_back(data: bytes) -> None:
    block = lz4.block.compress(data, mode="high_compression", store_size=False)

    assert rc3ds_lz4.decompress(block, len(data)) == data


@given(st.binary(max_size=200), st.integers(0, 4096))
def test_any_bytes_decode_or_are_refused(block: bytes, size: int) -> None:
    try:
        decoded = rc3ds_lz4.decompress(block, size)
    except ProtocolError:
        return
    assert len(decoded) == size
