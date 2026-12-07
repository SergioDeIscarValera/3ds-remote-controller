/* The vendored Monocypher against published test vectors, for the primitives pairing and
   sealed sessions use. The keyed BLAKE2b value comes from Python's hashlib, the host's side. */
#include "check.h"
#include "monocypher.h"

#include <stdint.h>
#include <string.h>

static void from_hex(const char *hex, uint8_t *out, size_t size)
{
    for (size_t index = 0; index < size; index++) {
        unsigned value = 0;
        sscanf(hex + 2 * index, "%2x", &value);
        out[index] = (uint8_t)value;
    }
}

static int equals_hex(const uint8_t *bytes, const char *hex)
{
    size_t size = strlen(hex) / 2;
    uint8_t expected[256];
    from_hex(hex, expected, size);
    return memcmp(bytes, expected, size) == 0;
}

/* RFC 7748, section 6.1. */
static void x25519_gives_both_sides_the_same_secret(void)
{
    uint8_t alice[32], bob[32], alice_public[32], bob_public[32], alice_shared[32], bob_shared[32];
    from_hex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a", alice, 32);
    from_hex("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb", bob, 32);

    crypto_x25519_public_key(alice_public, alice);
    crypto_x25519_public_key(bob_public, bob);
    crypto_x25519(alice_shared, alice, bob_public);
    crypto_x25519(bob_shared, bob, alice_public);

    CHECK(equals_hex(alice_public,
                     "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"));
    CHECK(
        equals_hex(bob_public, "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"));
    CHECK(equals_hex(alice_shared,
                     "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"));
    CHECK(memcmp(alice_shared, bob_shared, 32) == 0);
}

static const char SUNSCREEN[] = "Ladies and Gentlemen of the class of '99: If I could offer you "
                                "only one tip for the future, sunscreen would be it.";
static const char SUNSCREEN_SEALED[] =
    "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d63dbea45e8ca9671282fafb69da"
    "92728b1a71de0a9e060b2905d6a5b67ecd3b3692ddbd7f2d778b8c9803aee328091b58fab324e4fad67594558"
    "5808b4831d7bc3ff4def08e4b7a9de576d26586cec64b6116";

static void sunscreen_key(uint8_t key[32], uint8_t nonce[12], uint8_t extra[12])
{
    for (uint8_t index = 0; index < 32; index++)
        key[index] = (uint8_t)(0x80 + index);
    from_hex("070000004041424344454647", nonce, 12);
    from_hex("50515253c0c1c2c3c4c5c6c7", extra, 12);
}

/* RFC 8439, section 2.8.2. */
static void chacha20_poly1305_seals_as_the_rfc_does(void)
{
    uint8_t key[32], nonce[12], extra[12], sealed[sizeof SUNSCREEN - 1], tag[16];
    crypto_aead_ctx context;
    sunscreen_key(key, nonce, extra);

    crypto_aead_init_ietf(&context, key, nonce);
    crypto_aead_write(&context, sealed, tag, extra, sizeof extra, (const uint8_t *)SUNSCREEN,
                      sizeof SUNSCREEN - 1);

    CHECK(sizeof SUNSCREEN - 1 == 114);
    CHECK(equals_hex(sealed, SUNSCREEN_SEALED));
    CHECK(equals_hex(tag, "1ae10b594f09e26a7e902ecbd0600691"));
}

static void a_sealed_message_that_was_altered_does_not_open(void)
{
    uint8_t key[32], nonce[12], extra[12], sealed[sizeof SUNSCREEN - 1], tag[16];
    uint8_t opened[sizeof SUNSCREEN - 1];
    crypto_aead_ctx context;
    sunscreen_key(key, nonce, extra);
    from_hex(SUNSCREEN_SEALED, sealed, sizeof sealed);
    from_hex("1ae10b594f09e26a7e902ecbd0600691", tag, sizeof tag);

    crypto_aead_init_ietf(&context, key, nonce);
    CHECK(crypto_aead_read(&context, opened, tag, extra, sizeof extra, sealed, sizeof sealed) == 0);
    CHECK(memcmp(opened, SUNSCREEN, sizeof opened) == 0);

    sealed[40] ^= 1u;
    crypto_aead_init_ietf(&context, key, nonce);
    CHECK(crypto_aead_read(&context, opened, tag, extra, sizeof extra, sealed, sizeof sealed) != 0);
}

/* RFC 7693, appendix A, then a keyed hash checked against Python's hashlib. */
static void blake2b_hashes_as_the_rfc_and_python_do(void)
{
    static const uint8_t message[] = "rc3ds pairing";
    uint8_t hash[64], key[32], keyed[32];
    for (uint8_t index = 0; index < 32; index++)
        key[index] = index;

    crypto_blake2b(hash, sizeof hash, (const uint8_t *)"abc", 3);
    crypto_blake2b_keyed(keyed, sizeof keyed, key, sizeof key, message, sizeof message - 1);

    CHECK(equals_hex(hash, "ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d1"
                           "7d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923"));
    CHECK(equals_hex(keyed, "67896f971fe6273ba88011234c493b7ddb67ee55aa46f3fd92bd30098a8ce960"));
}

int main(void)
{
    RUN(x25519_gives_both_sides_the_same_secret);
    RUN(chacha20_poly1305_seals_as_the_rfc_does);
    RUN(a_sealed_message_that_was_altered_does_not_open);
    RUN(blake2b_hashes_as_the_rfc_and_python_do);
    return check_failures == 0 ? 0 : 1;
}
