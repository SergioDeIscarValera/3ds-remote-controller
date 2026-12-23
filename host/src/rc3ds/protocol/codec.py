from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, ClassVar, Self, cast, dataclass_transform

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


@dataclass_transform(frozen_default=True)
class _RecordType(type):
    """Makes frozen dataclasses with slots, but for the code that a dataclass compiles for
    each class: for all the messages it took a third of the time a command needs to start."""

    def __new__(cls, name: str, bases: tuple[type, ...], members: dict[str, Any]) -> _RecordType:
        slots = tuple(field.name for field in members.get("FIELDS", ()))
        return super().__new__(cls, name, bases, {**members, "__slots__": slots})


class Record(metaclass=_RecordType):
    """A fixed group of fields; messages are records, and so are the items of a sequence."""

    __slots__: ClassVar[tuple[str, ...]]
    FIELDS: ClassVar[tuple[Field, ...]]

    def __init__(self, *values: Any, **named: Any) -> None:
        names = self.__slots__
        given = dict(zip(names, values, strict=False)) | named
        if len(given) != len(values) + len(named) or given.keys() != set(names):
            raise TypeError(f"{type(self).__name__} takes {', '.join(names) or 'nothing'}")
        for name, value in given.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"{type(self).__name__} does not change")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"{type(self).__name__} does not change")

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self._values() == other._values()

    def __hash__(self) -> int:
        return hash(self._values())

    def __repr__(self) -> str:
        fields = zip(self.__slots__, self._values(), strict=True)
        return f"{type(self).__name__}({', '.join(f'{name}={value!r}' for name, value in fields)})"

    def _values(self) -> tuple[Any, ...]:
        return tuple(getattr(self, name) for name in self.__slots__)

    def replacing(self, **changed: Any) -> Self:
        """The same but for the fields given."""
        now = dict(zip(self.__slots__, self._values(), strict=True))
        return cast(Callable[..., Self], type(self))(**now | changed)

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
    TYPE: ClassVar[int]
