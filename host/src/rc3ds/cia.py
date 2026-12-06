import struct

_HEADER = struct.Struct("<IHHIIIIQ")
_HEADER_SIZE = 0x2020
_SECTION_ALIGNMENT = 64
_SIGNATURE_SIZES = {
    0x00010000: 0x200 + 0x3C,
    0x00010001: 0x100 + 0x3C,
    0x00010002: 0x3C + 0x40,
    0x00010003: 0x200 + 0x3C,
    0x00010004: 0x100 + 0x3C,
    0x00010005: 0x3C + 0x40,
}
_SIGNATURE_TYPE = struct.Struct(">I")
_TITLE_ID = struct.Struct(">Q")
_TITLE_ID_OFFSET_AFTER_SIGNATURE = 0x4C


class CiaError(ValueError):
    """The file is not a CIA this tool can read."""


def _aligned(size: int) -> int:
    return -(-size // _SECTION_ALIGNMENT) * _SECTION_ALIGNMENT


def _unpack(layout: struct.Struct, data: bytes, offset: int) -> tuple[int, ...]:
    if offset + layout.size > len(data):
        raise CiaError("the file ends before its title metadata")
    return layout.unpack_from(data, offset)


def title_id(cia: bytes) -> int:
    header_size, _, _, certificates_size, ticket_size, *_ = _unpack(_HEADER, cia, 0)
    if header_size != _HEADER_SIZE:
        raise CiaError(f"not a CIA: header size is 0x{header_size:X}, expected 0x{_HEADER_SIZE:X}")

    metadata = _aligned(header_size) + _aligned(certificates_size) + _aligned(ticket_size)
    (signature_type,) = _unpack(_SIGNATURE_TYPE, cia, metadata)
    if signature_type not in _SIGNATURE_SIZES:
        raise CiaError(f"unknown signature type 0x{signature_type:08X} in the title metadata")

    signed_block = metadata + _SIGNATURE_TYPE.size + _SIGNATURE_SIZES[signature_type]
    (identifier,) = _unpack(_TITLE_ID, cia, signed_block + _TITLE_ID_OFFSET_AFTER_SIGNATURE)
    return identifier
