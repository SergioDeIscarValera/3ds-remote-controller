#include "rc3ds/session.h"

#include "monocypher.h"

#include <string.h>

enum { NONCE_SIZE = 12, SEQUENCE_OFFSET = 4 };

static const char *const PROOF_LABELS[] = {
    [RC3DS_SESSION_CLIENT] = "rc3ds client proof",
    [RC3DS_SESSION_CONSOLE] = "rc3ds console proof",
};
static const char *const KEY_LABELS[] = {
    [RC3DS_SESSION_CLIENT] = "rc3ds client to console",
    [RC3DS_SESSION_CONSOLE] = "rc3ds console to client",
};

static void hash_with_label(const rc3ds_session_secrets *secrets, const char *label,
                            uint8_t out[32])
{
    crypto_blake2b_ctx context;
    crypto_blake2b_keyed_init(&context, 32, secrets->key, sizeof secrets->key);
    crypto_blake2b_update(&context, (const uint8_t *)label, strlen(label));
    crypto_blake2b_update(&context, secrets->id, sizeof secrets->id);
    crypto_blake2b_update(&context, secrets->client_nonce, sizeof secrets->client_nonce);
    crypto_blake2b_update(&context, secrets->console_nonce, sizeof secrets->console_nonce);
    crypto_blake2b_final(&context, out);
}

void rc3ds_session_proof(const rc3ds_session_secrets *secrets, rc3ds_session_side side,
                         uint8_t proof[RC3DS_SESSION_PROOF_SIZE])
{
    hash_with_label(secrets, PROOF_LABELS[side], proof);
}

bool rc3ds_session_proof_matches(const rc3ds_session_secrets *secrets, rc3ds_session_side side,
                                 const uint8_t proof[RC3DS_SESSION_PROOF_SIZE])
{
    uint8_t expected[RC3DS_SESSION_PROOF_SIZE];
    rc3ds_session_proof(secrets, side, expected);
    bool matches = crypto_verify32(expected, proof) == 0;
    crypto_wipe(expected, sizeof expected);
    return matches;
}

void rc3ds_session_start(rc3ds_session *session, const rc3ds_session_secrets *secrets,
                         rc3ds_session_side side)
{
    rc3ds_session_side other =
        side == RC3DS_SESSION_CLIENT ? RC3DS_SESSION_CONSOLE : RC3DS_SESSION_CLIENT;
    hash_with_label(secrets, KEY_LABELS[side], session->send_key);
    hash_with_label(secrets, KEY_LABELS[other], session->receive_key);
    session->sent = 0;
    session->received = 0;
}

void rc3ds_session_end(rc3ds_session *session)
{
    crypto_wipe(session, sizeof *session);
}

static void sequence_nonce(uint64_t sequence, uint8_t nonce[NONCE_SIZE])
{
    memset(nonce, 0, NONCE_SIZE);
    for (int index = 0; index < 8; index++)
        nonce[SEQUENCE_OFFSET + index] = (uint8_t)(sequence >> (8 * index));
}

void rc3ds_session_seal(rc3ds_session *session, const uint8_t header[RC3DS_FRAME_HEADER_SIZE],
                        uint8_t *payload, size_t length)
{
    uint8_t nonce[NONCE_SIZE];
    crypto_aead_ctx context;
    sequence_nonce(session->sent++, nonce);
    crypto_aead_init_ietf(&context, session->send_key, nonce);
    crypto_aead_write(&context, payload, payload + length, header, RC3DS_FRAME_HEADER_SIZE, payload,
                      length);
    crypto_wipe(&context, sizeof context);
}

bool rc3ds_session_open(rc3ds_session *session, const uint8_t header[RC3DS_FRAME_HEADER_SIZE],
                        uint8_t *payload, size_t sealed_length)
{
    uint8_t nonce[NONCE_SIZE];
    crypto_aead_ctx context;
    if (sealed_length < RC3DS_FRAME_TAG_SIZE)
        return false;
    size_t length = sealed_length - RC3DS_FRAME_TAG_SIZE;
    sequence_nonce(session->received, nonce);
    crypto_aead_init_ietf(&context, session->receive_key, nonce);
    bool opened = crypto_aead_read(&context, payload, payload + length, header,
                                   RC3DS_FRAME_HEADER_SIZE, payload, length) == 0;
    crypto_wipe(&context, sizeof context);
    if (opened)
        session->received++;
    return opened;
}
