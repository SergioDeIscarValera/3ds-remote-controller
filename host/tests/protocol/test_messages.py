from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rc3ds.protocol import messages
from rc3ds.protocol.codec import TEXT_MAX_LENGTH, Field, FieldType, Message, Record
from rc3ds.protocol.messages import (
    DirectoryEntry,
    DirectoryListResponse,
    DiscoverResponse,
    EntryKind,
    HelloResponse,
    Role,
)

MAX_BYTES_PER_CHARACTER = 4
INTEGER_RANGES = {
    FieldType.U8: (0, 2**8 - 1),
    FieldType.U16: (0, 2**16 - 1),
    FieldType.U32: (0, 2**32 - 1),
    FieldType.U64: (0, 2**64 - 1),
    FieldType.I32: (-(2**31), 2**31 - 1),
}
MESSAGE_CLASSES = [
    candidate
    for candidate in vars(messages).values()
    if isinstance(candidate, type) and issubclass(candidate, Message) and candidate is not Message
]


def records_of(record: type[Record]) -> st.SearchStrategy[Record]:
    return st.builds(record, **{field.name: values_for(field) for field in record.FIELDS})


def values_for(field: Field) -> st.SearchStrategy[Any]:
    if field.enum is not None:
        return st.sampled_from(field.enum)
    if field.record is not None:
        return st.lists(records_of(field.record), max_size=4).map(tuple)
    if field.wire_type is FieldType.TEXT:
        return st.text(max_size=TEXT_MAX_LENGTH // MAX_BYTES_PER_CHARACTER)
    if field.wire_type is FieldType.BYTES:
        return st.binary(max_size=TEXT_MAX_LENGTH)
    if field.wire_type is FieldType.REST:
        return st.binary(max_size=256)
    return st.integers(*INTEGER_RANGES[field.wire_type])


def test_hello_response_matches_the_bytes_the_core_produces() -> None:
    response = HelloResponse(
        role=Role.PROBE, build=42, title_id=0x000400000F3D5000, features=5, console_id=b"\xad\x6e"
    )
    assert response.encode() == bytes.fromhex("01 2a000000 00503d0f00000400 05000000 0200 ad6e")


def test_discover_response_matches_the_bytes_the_core_produces() -> None:
    response = DiscoverResponse(
        role=Role.AGENT, build=85, title_id=0x000400000F3D5A00, port=33300, name="3DS XL"
    )
    assert response.encode() == bytes.fromhex("00 55000000 005a3d0f00000400 1482 0600") + b"3DS XL"


def test_directory_entries_match_the_bytes_the_core_produces() -> None:
    listing = DirectoryListResponse(
        complete=1,
        entries=(
            DirectoryEntry(EntryKind.DIRECTORY, 0, "3ds"),
            DirectoryEntry(EntryKind.FILE, 1234, "a"),
        ),
    )
    assert listing.encode() == bytes.fromhex("01 01 00000000 0300 336473 00 d2040000 0100 61")


def test_the_schema_defines_messages() -> None:
    assert len(MESSAGE_CLASSES) >= 5


@pytest.mark.parametrize("message_class", MESSAGE_CLASSES, ids=lambda cls: cls.__name__)
@given(data=st.data())
def test_every_generated_message_round_trips(
    message_class: type[Message], data: st.DataObject
) -> None:
    values = {field.name: data.draw(values_for(field)) for field in message_class.FIELDS}
    message = message_class(**values)
    assert message_class.decode(message.encode()) == message
