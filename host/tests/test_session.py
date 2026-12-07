"""Sessions on the host's side, against the values device/core/tests/session_test.c checks."""

import pytest

from rc3ds.protocol.frame import FrameHeader, FrameKind
from rc3ds.session import Secrets, Session, Side, UnauthenticatedFrameError

SECRETS = Secrets(
    key=bytes.fromhex("830767a87815162f3cbcfa6b3ac5545c6e1283d934d1d46443ad78813821f901"),
    pairing_id=bytes.fromhex("ed0d9e9b271206b3ce4b09a9f1c51639"),
    client_nonce=bytes(range(16)),
    console_nonce=bytes(range(16, 32)),
)
SEALED_FIRST = bytes.fromhex(
    "52433344010110000500000013000000230c97ba275ab561322cc1744f486e398e4dba"
)
SEALED_SECOND = bytes.fromhex(
    "52433344010110000500000013000000f9a86bbb490adcaab67548a2b65878d3fc2511"
)
HEADER = FrameHeader(FrameKind.RESPONSE, 16, 5, 3 + 16).encode()


def test_proofs_match_the_console() -> None:
    assert SECRETS.proof(Side.CONSOLE).hex() == (
        "c3b0f3dc06531cc1fb98257704ab14652b6e2981fc3d91a26daed8f9829e0dea"
    )
    assert SECRETS.proof(Side.CLIENT).hex() == (
        "618c9f06ba4e86db776a3ef0812da6e9363ea64c8c236b692a96ed9a889ea34c"
    )


def test_frames_seal_as_the_console_seals_them() -> None:
    console = Session(SECRETS, Side.CONSOLE)

    assert HEADER + console.seal(HEADER, b"3DS") == SEALED_FIRST
    assert HEADER + console.seal(HEADER, b"3DS") == SEALED_SECOND


def test_the_client_opens_the_consoles_frames_in_order() -> None:
    client = Session(SECRETS, Side.CLIENT)

    assert client.open(HEADER, SEALED_FIRST[16:]) == b"3DS"
    assert client.open(HEADER, SEALED_SECOND[16:]) == b"3DS"
    assert client.received == 2


@pytest.mark.parametrize(
    ("header", "sealed"),
    [
        (HEADER, SEALED_SECOND[16:]),
        (FrameHeader(FrameKind.RESPONSE, 16, 6, 19).encode(), SEALED_FIRST[16:]),
        (HEADER, SEALED_FIRST[16:-1] + bytes([SEALED_FIRST[-1] ^ 1])),
        (HEADER, SEALED_FIRST[16:20]),
    ],
    ids=["reordered", "header altered", "tag altered", "truncated"],
)
def test_a_frame_that_does_not_authenticate_is_refused(header: bytes, sealed: bytes) -> None:
    client = Session(SECRETS, Side.CLIENT)

    with pytest.raises(UnauthenticatedFrameError):
        client.open(header, sealed)
    assert client.received == 0


def test_a_replayed_frame_is_refused() -> None:
    client = Session(SECRETS, Side.CLIENT)
    client.open(HEADER, SEALED_FIRST[16:])

    with pytest.raises(UnauthenticatedFrameError):
        client.open(HEADER, SEALED_FIRST[16:])


def test_a_side_cannot_open_its_own_frames() -> None:
    client = Session(SECRETS, Side.CLIENT)
    sealed = client.seal(HEADER, b"3DS")

    with pytest.raises(UnauthenticatedFrameError):
        client.open(HEADER, sealed)
