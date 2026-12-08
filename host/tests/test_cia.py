import struct

import pytest

from rc3ds.cia import CiaError, title_id

TITLE_ID = 0x000400000F3D5B00
RSA_2048_SHA256 = 0x00010004
RSA_4096_SHA256 = 0x00010003
SIGNATURE_BODY = {RSA_2048_SHA256: 0x100 + 0x3C, RSA_4096_SHA256: 0x200 + 0x3C}


def aligned(data: bytes) -> bytes:
    return data + bytes(-len(data) % 64)


def build_cia(
    identifier: int = TITLE_ID,
    *,
    signature_type: int = RSA_2048_SHA256,
    certificates_size: int = 0xA00,
    ticket_size: int = 0x350,
    header_size: int = 0x2020,
) -> bytes:
    metadata = (
        struct.pack(">I", signature_type)
        + bytes(SIGNATURE_BODY.get(signature_type, 0x13C))
        + bytes(0x4C)
        + struct.pack(">Q", identifier)
        + bytes(0x40)
    )
    header = struct.pack(
        "<IHHIIIIQ", header_size, 0, 0, certificates_size, ticket_size, len(metadata), 0, 0
    )
    return (
        aligned(header + bytes(0x2020 - len(header)))
        + aligned(bytes(certificates_size))
        + aligned(bytes(ticket_size))
        + aligned(metadata)
    )


MIDDLE_OF_THE_TITLE_ID = build_cia().index(struct.pack(">Q", TITLE_ID)) + 4


def test_reads_the_title_id() -> None:
    assert title_id(build_cia()) == TITLE_ID


def test_handles_other_signature_sizes() -> None:
    assert title_id(build_cia(signature_type=RSA_4096_SHA256)) == TITLE_ID


@pytest.mark.parametrize(("certificates_size", "ticket_size"), [(0, 0), (1, 63), (64, 65)])
def test_sections_are_aligned_to_64_bytes(certificates_size: int, ticket_size: int) -> None:
    built = build_cia(certificates_size=certificates_size, ticket_size=ticket_size)
    assert title_id(built) == TITLE_ID


def test_rejects_a_file_that_is_not_a_cia() -> None:
    with pytest.raises(CiaError, match="not a CIA"):
        title_id(build_cia(header_size=0x1000))


def test_rejects_an_unknown_signature_type() -> None:
    with pytest.raises(CiaError, match="signature type"):
        title_id(build_cia(signature_type=0x00020000))


@pytest.mark.parametrize("kept", [0, 16, 0x2020, 0x2040 + 0xA00, MIDDLE_OF_THE_TITLE_ID])
def test_rejects_a_truncated_file(kept: int) -> None:
    with pytest.raises(CiaError, match="ends before"):
        title_id(build_cia()[:kept])
