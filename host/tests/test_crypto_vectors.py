"""The host's crypto against the vectors the console's Monocypher is checked with, in
device/core/tests/crypto_vectors_test.c, so both sides of a session compute the same bytes."""

import hashlib

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ALICE = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
BOB = bytes.fromhex("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")

SUNSCREEN = (
    b"Ladies and Gentlemen of the class of '99: If I could offer you "
    b"only one tip for the future, sunscreen would be it."
)
SUNSCREEN_SEALED = bytes.fromhex(
    "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d63dbea45e8ca9671282fafb69da"
    "92728b1a71de0a9e060b2905d6a5b67ecd3b3692ddbd7f2d778b8c9803aee328091b58fab324e4fad67594558"
    "5808b4831d7bc3ff4def08e4b7a9de576d26586cec64b6116"
    "1ae10b594f09e26a7e902ecbd0600691"
)
SUNSCREEN_KEY = bytes(range(0x80, 0xA0))
SUNSCREEN_NONCE = bytes.fromhex("070000004041424344454647")
SUNSCREEN_EXTRA = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")


def _public(secret: bytes) -> bytes:
    key = X25519PrivateKey.from_private_bytes(secret).public_key()
    return key.public_bytes(Encoding.Raw, PublicFormat.Raw)


def test_x25519_gives_both_sides_the_same_secret() -> None:
    """RFC 7748, section 6.1."""
    alice, bob = (
        X25519PrivateKey.from_private_bytes(ALICE),
        X25519PrivateKey.from_private_bytes(BOB),
    )

    alice_shared = alice.exchange(X25519PublicKey.from_public_bytes(_public(BOB)))
    bob_shared = bob.exchange(X25519PublicKey.from_public_bytes(_public(ALICE)))

    assert (
        _public(ALICE).hex() == "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
    )
    assert _public(BOB).hex() == "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"
    assert alice_shared.hex() == "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"
    assert alice_shared == bob_shared


def test_chacha20_poly1305_seals_as_the_rfc_does() -> None:
    """RFC 8439, section 2.8.2."""
    sealed = ChaCha20Poly1305(SUNSCREEN_KEY).encrypt(SUNSCREEN_NONCE, SUNSCREEN, SUNSCREEN_EXTRA)

    assert sealed == SUNSCREEN_SEALED


def test_a_sealed_message_that_was_altered_does_not_open() -> None:
    cipher = ChaCha20Poly1305(SUNSCREEN_KEY)
    assert cipher.decrypt(SUNSCREEN_NONCE, SUNSCREEN_SEALED, SUNSCREEN_EXTRA) == SUNSCREEN

    altered = bytearray(SUNSCREEN_SEALED)
    altered[40] ^= 1
    with pytest.raises(InvalidTag):
        cipher.decrypt(SUNSCREEN_NONCE, bytes(altered), SUNSCREEN_EXTRA)


def test_blake2b_hashes_as_the_rfc_and_the_console_do() -> None:
    """RFC 7693, appendix A, then the keyed hash the console's test checks."""
    keyed = hashlib.blake2b(b"rc3ds pairing", digest_size=32, key=bytes(range(32)))

    assert hashlib.blake2b(b"abc").hexdigest() == (
        "ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d1"
        "7d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923"
    )
    assert keyed.hexdigest() == "67896f971fe6273ba88011234c493b7ddb67ee55aa46f3fd92bd30098a8ce960"
