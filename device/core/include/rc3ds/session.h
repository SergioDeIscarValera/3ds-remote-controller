#ifndef RC3DS_SESSION_H
#define RC3DS_SESSION_H

#include "rc3ds/frame.h"
#include "rc3ds/pairings.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_SESSION_NONCE_SIZE 16
#define RC3DS_SESSION_PROOF_SIZE 32
#define RC3DS_SESSION_KEY_SIZE 32

typedef enum {
    RC3DS_SESSION_CLIENT,
    RC3DS_SESSION_CONSOLE,
} rc3ds_session_side;

/* What both sides know once each has proved the pairing key. */
typedef struct {
    uint8_t key[RC3DS_PAIRING_KEY_SIZE];
    uint8_t id[RC3DS_PAIRING_ID_SIZE];
    uint8_t client_nonce[RC3DS_SESSION_NONCE_SIZE];
    uint8_t console_nonce[RC3DS_SESSION_NONCE_SIZE];
} rc3ds_session_secrets;

typedef struct {
    uint8_t send_key[RC3DS_SESSION_KEY_SIZE];
    uint8_t receive_key[RC3DS_SESSION_KEY_SIZE];
    uint64_t sent;
    uint64_t received;
} rc3ds_session;

/* The proof the given side sends. */
void rc3ds_session_proof(const rc3ds_session_secrets *secrets, rc3ds_session_side side,
                         uint8_t proof[RC3DS_SESSION_PROOF_SIZE]);

/* Compares in constant time. */
bool rc3ds_session_proof_matches(const rc3ds_session_secrets *secrets, rc3ds_session_side side,
                                 const uint8_t proof[RC3DS_SESSION_PROOF_SIZE]);

void rc3ds_session_start(rc3ds_session *session, const rc3ds_session_secrets *secrets,
                         rc3ds_session_side side);

void rc3ds_session_end(rc3ds_session *session);

/* Seals length bytes of payload in place and writes the tag right after them. The header,
   which already counts the tag in its payload length, is authenticated. */
void rc3ds_session_seal(rc3ds_session *session, const uint8_t header[RC3DS_FRAME_HEADER_SIZE],
                        uint8_t *payload, size_t length);

/* Opens a sealed payload of sealed_length bytes, tag included, in place. Returns false,
   leaving the sequence where it was, when the frame was altered, replayed or reordered. */
bool rc3ds_session_open(rc3ds_session *session, const uint8_t header[RC3DS_FRAME_HEADER_SIZE],
                        uint8_t *payload, size_t sealed_length);

#endif
