/* Sessions against values from Python's cryptography and hashlib, the host's side, for the
   pairing in device/agent/tests/pairing_test.c and fixed nonces. */
#include "check.h"
#include "rc3ds/session.h"

#include <stdio.h>
#include <string.h>

static const char CONSOLE_PROOF[] =
    "c3b0f3dc06531cc1fb98257704ab14652b6e2981fc3d91a26daed8f9829e0dea";
static const char CLIENT_PROOF[] =
    "618c9f06ba4e86db776a3ef0812da6e9363ea64c8c236b692a96ed9a889ea34c";
static const char CLIENT_TO_CONSOLE[] =
    "9a37545220eef129690235076a7933ea0f236a06076a5db28e3b50e6dc5b3933";
static const char CONSOLE_TO_CLIENT[] =
    "80472352b38d4183b4ef6f921890c9d27fa35ff1456716c296bef3068cbe2d97";
/* A response of type 16 to request 5 carrying "3DS", the first and the second sealed. */
static const char SEALED_FIRST[] = "52433344010110000500000013000000230c97ba275ab561322cc1744f486e"
                                   "398e4dba";
static const char SEALED_SECOND[] = "52433344010110000500000013000000f9a86bbb490adcaab67548a2b65878"
                                    "d3fc2511";

enum { SEALED_SIZE = RC3DS_FRAME_HEADER_SIZE + 3 + RC3DS_FRAME_TAG_SIZE };

static void from_hex(const char *hex, uint8_t *out, size_t size)
{
    for (size_t index = 0; index < size; index++) {
        unsigned value = 0;
        sscanf(hex + 2 * index, "%2x", &value);
        out[index] = (uint8_t)value;
    }
}

static bool equals_hex(const uint8_t *bytes, const char *hex)
{
    uint8_t expected[64];
    size_t size = strlen(hex) / 2;
    from_hex(hex, expected, size);
    return memcmp(bytes, expected, size) == 0;
}

static rc3ds_session_secrets secrets(void)
{
    rc3ds_session_secrets made;
    from_hex("830767a87815162f3cbcfa6b3ac5545c6e1283d934d1d46443ad78813821f901", made.key,
             sizeof made.key);
    from_hex("ed0d9e9b271206b3ce4b09a9f1c51639", made.id, sizeof made.id);
    for (uint8_t index = 0; index < RC3DS_SESSION_NONCE_SIZE; index++) {
        made.client_nonce[index] = index;
        made.console_nonce[index] = (uint8_t)(index + 16);
    }
    return made;
}

static void header_for(uint8_t header[RC3DS_FRAME_HEADER_SIZE])
{
    rc3ds_frame_header fields = {
        .kind = RC3DS_FRAME_RESPONSE,
        .type = 16,
        .request_id = 5,
        .payload_length = 3 + RC3DS_FRAME_TAG_SIZE,
    };
    rc3ds_frame_header_encode(&fields, header);
}

static void proofs_and_keys_match_python(void)
{
    rc3ds_session_secrets shared = secrets();
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE];
    rc3ds_session console, client;

    rc3ds_session_proof(&shared, RC3DS_SESSION_CONSOLE, proof);
    CHECK(equals_hex(proof, CONSOLE_PROOF));
    rc3ds_session_proof(&shared, RC3DS_SESSION_CLIENT, proof);
    CHECK(equals_hex(proof, CLIENT_PROOF));
    CHECK(rc3ds_session_proof_matches(&shared, RC3DS_SESSION_CLIENT, proof));
    CHECK(!rc3ds_session_proof_matches(&shared, RC3DS_SESSION_CONSOLE, proof));

    rc3ds_session_start(&console, &shared, RC3DS_SESSION_CONSOLE);
    rc3ds_session_start(&client, &shared, RC3DS_SESSION_CLIENT);
    CHECK(equals_hex(console.send_key, CONSOLE_TO_CLIENT));
    CHECK(equals_hex(console.receive_key, CLIENT_TO_CONSOLE));
    CHECK(memcmp(client.send_key, console.receive_key, RC3DS_SESSION_KEY_SIZE) == 0);
    CHECK(memcmp(client.receive_key, console.send_key, RC3DS_SESSION_KEY_SIZE) == 0);
}

static void sealed_frames_match_python_and_open_in_order(void)
{
    rc3ds_session_secrets shared = secrets();
    rc3ds_session console, client;
    uint8_t first[SEALED_SIZE], second[SEALED_SIZE];
    rc3ds_session_start(&console, &shared, RC3DS_SESSION_CONSOLE);
    rc3ds_session_start(&client, &shared, RC3DS_SESSION_CLIENT);

    uint8_t *frames[] = {first, second};
    for (int index = 0; index < 2; index++) {
        header_for(frames[index]);
        memcpy(frames[index] + RC3DS_FRAME_HEADER_SIZE, "3DS", 3);
        rc3ds_session_seal(&console, frames[index], frames[index] + RC3DS_FRAME_HEADER_SIZE, 3);
    }

    CHECK(equals_hex(first, SEALED_FIRST));
    CHECK(equals_hex(second, SEALED_SECOND));
    CHECK(rc3ds_session_open(&client, first, first + RC3DS_FRAME_HEADER_SIZE, 3 + 16));
    CHECK(memcmp(first + RC3DS_FRAME_HEADER_SIZE, "3DS", 3) == 0);
    CHECK(rc3ds_session_open(&client, second, second + RC3DS_FRAME_HEADER_SIZE, 3 + 16));
    CHECK(client.received == 2);
}

static void a_frame_out_of_order_altered_or_replayed_does_not_open(void)
{
    rc3ds_session_secrets shared = secrets();
    rc3ds_session client;
    uint8_t first[SEALED_SIZE], second[SEALED_SIZE];
    rc3ds_session_start(&client, &shared, RC3DS_SESSION_CLIENT);
    from_hex(SEALED_FIRST, first, sizeof first);
    from_hex(SEALED_SECOND, second, sizeof second);

    CHECK(!rc3ds_session_open(&client, second, second + RC3DS_FRAME_HEADER_SIZE, 19));
    CHECK(client.received == 0);

    first[9] ^= 1; /* the request id, in the authenticated header */
    CHECK(!rc3ds_session_open(&client, first, first + RC3DS_FRAME_HEADER_SIZE, 19));
    first[9] ^= 1;
    first[RC3DS_FRAME_HEADER_SIZE + 1] ^= 1;
    CHECK(!rc3ds_session_open(&client, first, first + RC3DS_FRAME_HEADER_SIZE, 19));
    first[RC3DS_FRAME_HEADER_SIZE + 1] ^= 1;
    CHECK(!rc3ds_session_open(&client, first, first + RC3DS_FRAME_HEADER_SIZE, 15));

    uint8_t replayed[SEALED_SIZE];
    memcpy(replayed, first, sizeof first);
    CHECK(rc3ds_session_open(&client, first, first + RC3DS_FRAME_HEADER_SIZE, 19));
    CHECK(!rc3ds_session_open(&client, replayed, replayed + RC3DS_FRAME_HEADER_SIZE, 19));
}

static void a_client_cannot_open_its_own_frames(void)
{
    rc3ds_session_secrets shared = secrets();
    rc3ds_session client;
    uint8_t frame[SEALED_SIZE];
    rc3ds_session_start(&client, &shared, RC3DS_SESSION_CLIENT);
    header_for(frame);
    memcpy(frame + RC3DS_FRAME_HEADER_SIZE, "3DS", 3);

    rc3ds_session_seal(&client, frame, frame + RC3DS_FRAME_HEADER_SIZE, 3);

    CHECK(!rc3ds_session_open(&client, frame, frame + RC3DS_FRAME_HEADER_SIZE, 19));
}

static void ending_a_session_wipes_its_keys(void)
{
    rc3ds_session_secrets shared = secrets();
    rc3ds_session session;
    static const uint8_t ZERO[sizeof session] = {0};
    rc3ds_session_start(&session, &shared, RC3DS_SESSION_CONSOLE);

    rc3ds_session_end(&session);

    CHECK(memcmp(&session, ZERO, sizeof session) == 0);
}

int main(void)
{
    RUN(proofs_and_keys_match_python);
    RUN(sealed_frames_match_python_and_open_in_order);
    RUN(a_frame_out_of_order_altered_or_replayed_does_not_open);
    RUN(a_client_cannot_open_its_own_frames);
    RUN(ending_a_session_wipes_its_keys);
    return check_failures == 0 ? 0 : 1;
}
