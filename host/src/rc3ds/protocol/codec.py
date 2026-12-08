from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, ClassVar, Self, cast

from rc3ds.protocol.errors import MalformedPayloadError

TEXT_MAX_LENGTH = 1024

_TEXT_LENGTH = struct.Struct("<H")


class FieldType(Enum):
    U8 = "<B"
    U16 = "<H"
    U32 = "<I"
    U64 = "<Q"
    I32 = "<i"
    TEXT = "text"
    BYTES = "bytes"
    REST = "rest"


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    wire_type: FieldType
    enum: type[IntEnum] | None = None
    record: type[Record] | None = None


class _Reader:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self._position = 0

    def take(self, size: int) -> bytes:
        end = self._position + size
        if end > len(self._payload):
            raise MalformedPayloadError(f"payload ends {end - len(self._payload)} bytes early")
        chunk = self._payload[self._position : end]
        self._position = end
        return chunk

    def take_rest(self) -> bytes:
        return self.take(len(self._payload) - self._position)

    @property
    def at_end(self) -> bool:
        return self._position == len(self._payload)

    def expect_end(self) -> None:
        trailing = len(self._payload) - self._position
        if trailing:
            raise MalformedPayloadError(f"{trailing} unexpected bytes after the last field")


def _encode_bytes(name: str, data: bytes) -> bytes:
    if len(data) > TEXT_MAX_LENGTH:
        raise ValueError(f"{name}: {len(data)} bytes, limit {TEXT_MAX_LENGTH}")
    return _TEXT_LENGTH.pack(len(data)) + data


def _decode_bytes(name: str, reader: _Reader) -> bytes:
    (length,) = _TEXT_LENGTH.unpack(reader.take(_TEXT_LENGTH.size))
    if length > TEXT_MAX_LENGTH:
        raise MalformedPayloadError(f"{name}: {length} bytes, limit {TEXT_MAX_LENGTH}")
    return reader.take(length)


def _decode_text(name: str, reader: _Reader) -> str:
    try:
        return _decode_bytes(name, reader).decode()
    except UnicodeDecodeError as error:
        raise MalformedPayloadError(f"{name}: text is not UTF-8") from error


def _encode_scalar(field: Field, value: int) -> bytes:
    try:
        return struct.pack(field.wire_type.value, value)
    except struct.error as error:
        raise ValueError(f"{field.name}: {value} does not fit in {field.wire_type.name}") from error


def _decode_scalar(field: Field, reader: _Reader) -> int:
    layout = struct.Struct(field.wire_type.value)
    (value,) = layout.unpack(reader.take(layout.size))
    if field.enum is None:
        return int(value)
    try:
        return field.enum(value)
    except ValueError as error:
        expected = field.enum.__name__
        raise MalformedPayloadError(f"{field.name}: {value} is not a {expected}") from error


def _encode_field(field: Field, value: Any) -> bytes:
    if field.wire_type is FieldType.TEXT:
        return _encode_bytes(field.name, value.encode())
    if field.wire_type is FieldType.BYTES:
        return _encode_bytes(field.name, bytes(value))
    if field.record is not None:
        return b"".join(record.encode() for record in value)
    if field.wire_type is FieldType.REST:
        return bytes(value)
    return _encode_scalar(field, value)


def _decode_field(field: Field, reader: _Reader) -> Any:
    if field.wire_type is FieldType.TEXT:
        return _decode_text(field.name, reader)
    if field.wire_type is FieldType.BYTES:
        return _decode_bytes(field.name, reader)
    if field.record is not None:
        return field.record.decode_sequence(reader.take_rest())
    if field.wire_type is FieldType.REST:
        return reader.take_rest()
    return _decode_scalar(field, reader)


class Record:
    """A fixed group of fields; messages are records, and so are the items of a sequence."""

    __slots__ = ()

    FIELDS: ClassVar[tuple[Field, ...]]

    def encode(self) -> bytes:
        return b"".join(_encode_field(field, getattr(self, field.name)) for field in self.FIELDS)

    @classmethod
    def _read(cls, reader: _Reader) -> Self:
        values = {field.name: _decode_field(field, reader) for field in cls.FIELDS}
        return cast(Callable[..., Self], cls)(**values)

    @classmethod
    def decode(cls, payload: bytes) -> Self:
        reader = _Reader(payload)
        record = cls._read(reader)
        reader.expect_end()
        return record

    @classmethod
    def decode_sequence(cls, data: bytes) -> tuple[Self, ...]:
        reader = _Reader(data)
        records: list[Self] = []
        while not reader.at_end:
            records.append(cls._read(reader))
        return tuple(records)


class Message(Record):
    __slots__ = ()

    TYPE: ClassVar[int]
