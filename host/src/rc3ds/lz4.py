"""Decodes one LZ4 block, the format the probe compresses screenshots in.

A block is a run of sequences: a token whose high half counts literal bytes and
whose low half counts match bytes beyond the minimum of four, the literals, then
a little-endian offset back into the output. Counts of 15 continue in the bytes
that follow. The last sequence has literals only.
"""

from __future__ import annotations

from rc3ds.protocol.errors import ProtocolError

_MIN_MATCH = 4
_EXTENDED = 15
_MORE = 255


def decompress(block: bytes, size: int) -> bytes:
    """The size bytes block holds; ProtocolError when it does not hold exactly that."""
    out = bytearray()
    view = memoryview(block)
    position = 0
    while True:
        token = _byte(block, position)
        position += 1
        literals, position = _length(block, position, token >> 4)
        if position + literals > len(block):
            raise ProtocolError("an LZ4 block ends inside its literals")
        _require_room(out, literals, size)
        out += view[position : position + literals]
        position += literals
        if position == len(block):
            break
        if position + 2 > len(block):
            raise ProtocolError("an LZ4 block ends inside an offset")
        offset = block[position] | block[position + 1] << 8
        position += 2
        if not 0 < offset <= len(out):
            raise ProtocolError(f"an LZ4 offset of {offset} points before the start")
        match, position = _length(block, position, token & 0x0F)
        match += _MIN_MATCH
        _require_room(out, match, size)
        _copy_match(out, offset, match)
    if len(out) != size:
        raise ProtocolError(f"an LZ4 block held {len(out)} bytes instead of {size}")
    return bytes(out)


def _byte(block: bytes, position: int) -> int:
    if position >= len(block):
        raise ProtocolError("an LZ4 block ends early")
    return block[position]


def _length(block: bytes, position: int, length: int) -> tuple[int, int]:
    if length != _EXTENDED:
        return length, position
    while True:
        extra = _byte(block, position)
        position += 1
        length += extra
        if extra != _MORE:
            return length, position


def _require_room(out: bytearray, count: int, size: int) -> None:
    if len(out) + count > size:
        raise ProtocolError(f"an LZ4 block holds more than {size} bytes")


def _copy_match(out: bytearray, offset: int, length: int) -> None:
    start = len(out) - offset
    if offset >= length:
        out += out[start : start + length]
        return
    pattern = bytes(out[start:])
    out += (pattern * (length // offset + 1))[:length]
