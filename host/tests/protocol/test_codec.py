from collections.abc import Callable
from enum import IntEnum
from typing import ClassVar

import pytest

from rc3ds.protocol.codec import TEXT_MAX_LENGTH, Field, FieldType, Message, Record
from rc3ds.protocol.errors import MalformedPayloadError


class Colour(IntEnum):
    RED = 1
    BLUE = 2


class Fixed(Message):
    TYPE: ClassVar[int] = 1
    FIELDS: ClassVar[tuple[Field, ...]] = (
        Field("tiny", FieldType.U8),
        Field("small", FieldType.U16),
        Field("medium", FieldType.U32),
        Field("large", FieldType.U64),
        Field("negative", FieldType.I32),
        Field("name", FieldType.TEXT),
    )

    tiny: int
    small: int
    medium: int
    large: int
    negative: int
    name: str


class Stream(Message):
    TYPE: ClassVar[int] = 2
    FIELDS: ClassVar[tuple[Field, ...]] = (
        Field("sequence", FieldType.U16),
        Field("rest", FieldType.REST),
    )

    sequence: int
    rest: bytes


class Keyed(Message):
    TYPE: ClassVar[int] = 4
    FIELDS: ClassVar[tuple[Field, ...]] = (Field("key", FieldType.BYTES),)

    key: bytes


class Painted(Message):
    TYPE: ClassVar[int] = 3
    FIELDS: ClassVar[tuple[Field, ...]] = (Field("colour", FieldType.U8, Colour),)

    colour: Colour


GOLDEN_FIXED = bytes.fromhex("ab 3412 efbeadde 0807060504030201 feffffff 0300 334453")
GOLDEN_SAMPLE = Fixed(
    tiny=0xAB,
    small=0x1234,
    medium=0xDEADBEEF,
    large=0x0102030405060708,
    negative=-2,
    name="3DS",
)
TEXT_PREFIX_OFFSET = len(GOLDEN_FIXED) - 5


def test_encodes_the_golden_bytes() -> None:
    assert GOLDEN_SAMPLE.encode() == GOLDEN_FIXED


def test_decodes_the_golden_bytes() -> None:
    assert Fixed.decode(GOLDEN_FIXED) == GOLDEN_SAMPLE


@pytest.mark.parametrize("length", range(len(GOLDEN_FIXED)))
def test_reports_every_truncated_payload(length: int) -> None:
    with pytest.raises(MalformedPayloadError, match="early"):
        Fixed.decode(GOLDEN_FIXED[:length])


def test_reports_trailing_bytes() -> None:
    with pytest.raises(MalformedPayloadError, match="unexpected"):
        Fixed.decode(GOLDEN_FIXED + b"\x00")


def test_text_at_the_limit_round_trips() -> None:
    text = "x" * TEXT_MAX_LENGTH
    assert Fixed.decode(Fixed(0, 0, 0, 0, 0, text).encode()).name == text


def test_refuses_to_encode_text_over_the_limit() -> None:
    with pytest.raises(ValueError, match="limit"):
        Fixed(0, 0, 0, 0, 0, "x" * (TEXT_MAX_LENGTH + 1)).encode()


def test_counts_the_text_limit_in_bytes_not_characters() -> None:
    with pytest.raises(ValueError, match="limit"):
        Fixed(0, 0, 0, 0, 0, "ñ" * (TEXT_MAX_LENGTH // 2 + 1)).encode()


def test_rejects_a_declared_text_length_over_the_limit() -> None:
    payload = bytearray(GOLDEN_FIXED + bytes(TEXT_MAX_LENGTH + 1))
    payload[TEXT_PREFIX_OFFSET : TEXT_PREFIX_OFFSET + 2] = (TEXT_MAX_LENGTH + 1).to_bytes(
        2, "little"
    )
    with pytest.raises(MalformedPayloadError, match="limit"):
        Fixed.decode(bytes(payload))


def test_rejects_text_that_is_not_utf8() -> None:
    with pytest.raises(MalformedPayloadError, match="UTF-8"):
        Fixed.decode(GOLDEN_FIXED[:-3] + b"\xff\xfe\xfd")


def test_bytes_carry_any_value_with_a_length() -> None:
    golden = bytes.fromhex("0300 ff00fe")

    assert Keyed(b"\xff\x00\xfe").encode() == golden
    assert Keyed.decode(golden) == Keyed(b"\xff\x00\xfe")
    with pytest.raises(MalformedPayloadError, match="early"):
        Keyed.decode(golden[:-1])


def test_limits_bytes_length_in_both_directions() -> None:
    with pytest.raises(ValueError, match="limit"):
        Keyed(bytes(TEXT_MAX_LENGTH + 1)).encode()
    with pytest.raises(MalformedPayloadError, match="limit"):
        Keyed.decode((TEXT_MAX_LENGTH + 1).to_bytes(2, "little") + bytes(TEXT_MAX_LENGTH + 1))
    assert Keyed.decode(Keyed(bytes(TEXT_MAX_LENGTH)).encode()).key == bytes(TEXT_MAX_LENGTH)


@pytest.mark.parametrize(
    "sample",
    [
        Fixed(256, 0, 0, 0, 0, ""),
        Fixed(0, -1, 0, 0, 0, ""),
        Fixed(0, 0, 2**32, 0, 0, ""),
        Fixed(0, 0, 0, 2**64, 0, ""),
        Fixed(0, 0, 0, 0, 2**31, ""),
    ],
)
def test_refuses_integers_that_do_not_fit(sample: Fixed) -> None:
    with pytest.raises(ValueError, match="does not fit"):
        sample.encode()


def test_rest_takes_whatever_follows() -> None:
    assert Stream.decode(bytes.fromhex("0201 aabbcc")) == Stream(0x0102, bytes.fromhex("aabbcc"))


def test_rest_may_be_empty() -> None:
    assert Stream.decode(bytes.fromhex("0700")) == Stream(7, b"")


def test_enum_fields_decode_to_the_enum() -> None:
    decoded = Painted.decode(b"\x02")
    assert decoded.colour is Colour.BLUE
    assert Painted(Colour.RED).encode() == b"\x01"


def test_rejects_a_value_outside_the_enum() -> None:
    with pytest.raises(MalformedPayloadError, match="not a Colour"):
        Painted.decode(b"\x09")


class Entry(Record):
    FIELDS: ClassVar[tuple[Field, ...]] = (
        Field("size", FieldType.U32),
        Field("name", FieldType.TEXT),
    )

    size: int
    name: str


class Listing(Message):
    TYPE: ClassVar[int] = 4
    FIELDS: ClassVar[tuple[Field, ...]] = (
        Field("complete", FieldType.U8),
        Field("entries", FieldType.REST, record=Entry),
    )

    complete: int
    entries: tuple[Entry, ...]


def test_records_follow_one_another_without_separators() -> None:
    listing = Listing(complete=1, entries=(Entry(5, "a"), Entry(0x10203, "bc")))

    assert listing.encode() == bytes.fromhex("01 05000000 0100 61 03020100 0200 6263")


def test_a_record_sequence_round_trips() -> None:
    listing = Listing(complete=0, entries=(Entry(1, "x.cia"), Entry(2, "é")))

    assert Listing.decode(listing.encode()) == listing


def test_an_empty_sequence_is_no_bytes() -> None:
    assert Listing.decode(b"\x01") == Listing(complete=1, entries=())


def test_a_record_cut_short_is_malformed() -> None:
    cut = Listing(complete=1, entries=(Entry(1, "name"),)).encode()[:-1]

    with pytest.raises(MalformedPayloadError):
        Listing.decode(cut)


def test_records_are_equal_when_their_fields_are() -> None:
    entry = Entry(1, "name")

    assert entry == Entry(name="name", size=1)
    assert hash(entry) == hash(Entry(1, "name"))
    assert entry != Entry(2, "name")
    assert entry != Listing(1, ())
    assert repr(entry) == "Entry(size=1, name='name')"


def test_a_record_does_not_change() -> None:
    entry = Entry(1, "name")

    with pytest.raises(AttributeError):
        entry.size = 2  # type: ignore[misc]
    with pytest.raises(AttributeError):
        del entry.size
    assert entry.replacing(size=2) == Entry(2, "name")
    assert entry == Entry(1, "name")


@pytest.mark.parametrize(
    ("values", "named"),
    [((1,), {}), ((1, "a", 2), {}), ((1, "a"), {"size": 2}), ((1,), {"nam": "a"})],
)
def test_a_record_takes_each_field_once(
    values: tuple[object, ...], named: dict[str, object]
) -> None:
    make: Callable[..., Entry] = Entry

    with pytest.raises(TypeError):
        make(*values, **named)
