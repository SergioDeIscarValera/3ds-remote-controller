/* A server that holds sessions. The pairing, nonces and proofs are those of session_test.c,
   whose values come from the host's side. */
#include "check.h"
#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdio.h>
#include <string.h>

enum {
    SINK_CAPACITY = 0x2100,
    CUSTOM_TYPE = 100,
    FRAME_CAPACITY = 0x1100,
    LARGE = 0x1000,
};

static const char KEY[] = "830767a87815162f3cbcfa6b3ac5545c6e1283d934d1d46443ad78813821f901";
static const char ID[] = "ed0d9e9b271206b3ce4b09a9f1c51639";
static const char CONSOLE_PROOF[] =
    "c3b0f3dc06531cc1fb98257704ab14652b6e2981fc3d91a26daed8f9829e0dea";
static const char CLIENT_PROOF[] =
    "618c9f06ba4e86db776a3ef0812da6e9363ea64c8c236b692a96ed9a889ea34c";

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
    size_t read_position;
} sink;

typedef struct {
    rc3ds_frame_header header;
    uint8_t *payload;
} response;

typedef struct {
    rc3ds_server server;
    sink written;
    int custom_calls;
    int lookups;
    rc3ds_session_secrets client;
    rc3ds_session session;
    bool open;
} fixture;

static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_AGENT,
    .console_id = {(const uint8_t *)"0123456789abcdef", 16},
};

static void from_hex(const char *hex, uint8_t *out, size_t size)
{
    for (size_t index = 0; index < size; index++) {
        unsigned value = 0;
        sscanf(hex + 2 * index, "%2x", &value);
        out[index] = (uint8_t)value;
    }
}

static bool equals_hex(const uint8_t *bytes, size_t size, const char *hex)
{
    uint8_t expected[64];
    if (size != strlen(hex) / 2)
        return false;
    from_hex(hex, expected, size);
    return memcmp(bytes, expected, size) == 0;
}

static bool find_key(void *context, const uint8_t id[RC3DS_PAIRING_ID_SIZE],
                     uint8_t key[RC3DS_PAIRING_KEY_SIZE])
{
    uint8_t known[RC3DS_PAIRING_ID_SIZE];
    ((fixture *)context)->lookups++;
    from_hex(ID, known, sizeof known);
    if (memcmp(id, known, sizeof known) != 0)
        return false;
    from_hex(KEY, key, RC3DS_PAIRING_KEY_SIZE);
    return true;
}

static void console_nonce(void *context, uint8_t *out, size_t size)
{
    (void)context;
    for (size_t index = 0; index < size; index++)
        out[index] = (uint8_t)(index + 16);
}

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *out = context;
    if (out->size + size > SINK_CAPACITY)
        return false;
    memcpy(out->bytes + out->size, data, size);
    out->size += size;
    return true;
}

static void handle_custom(void *context, const rc3ds_request *request)
{
    fixture *test = context;
    test->custom_calls++;
    rc3ds_ping_response reply = {.token = (uint32_t)request->length};
    rc3ds_request_reply(request, &RC3DS_PING_RESPONSE_LAYOUT, &reply);
}

static void handle_echo(void *context, const rc3ds_request *request)
{
    (void)context;
    rc3ds_memory_read_response reply = {{request->payload, (uint32_t)request->length}};
    rc3ds_request_reply(request, &RC3DS_MEMORY_READ_RESPONSE_LAYOUT, &reply);
}

static int runs;

static void run_and_count(void (*work)(void *context), void *context)
{
    runs++;
    work(context);
}

static void start(fixture *test)
{
    static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
    static rc3ds_route routes[2];

    memset(test, 0, sizeof *test);
    test->open = true;
    routes[0] = (rc3ds_route){CUSTOM_TYPE, handle_custom, test};
    routes[1] = (rc3ds_route){RC3DS_TYPE_MEMORY_READ, handle_echo, test};
    from_hex(KEY, test->client.key, sizeof test->client.key);
    from_hex(ID, test->client.id, sizeof test->client.id);
    for (uint8_t index = 0; index < RC3DS_SESSION_NONCE_SIZE; index++)
        test->client.client_nonce[index] = index;
    rc3ds_server_config config = {
        .identity = IDENTITY,
        .security = {test, find_key, console_nonce},
        .routes = routes,
        .route_count = 2,
        .write = write_to_sink,
        .write_context = &test->written,
        .run_large = run_and_count,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&test->server, &config);
}

static void feed(fixture *test, uint16_t type, const uint8_t *payload, size_t length, bool sealed)
{
    uint8_t frame[FRAME_CAPACITY];
    size_t wire_length = length + (sealed ? RC3DS_FRAME_TAG_SIZE : 0);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = type,
        .request_id = 9,
        .payload_length = (uint32_t)wire_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    memcpy(frame + RC3DS_FRAME_HEADER_SIZE, payload, length);
    if (sealed)
        rc3ds_session_seal(&test->session, frame, frame + RC3DS_FRAME_HEADER_SIZE, length);
    test->open = rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + wire_length);
}

static void send_message(fixture *test, const rc3ds_layout *layout, const void *message,
                         bool sealed)
{
    uint8_t payload[FRAME_CAPACITY];
    size_t length = 0;
    rc3ds_message_encode(layout, message, payload, sizeof payload, &length);
    feed(test, layout->message_type, payload, length, sealed);
}

static bool next_response(fixture *test, response *out, bool sealed)
{
    sink *written = &test->written;
    if (written->size - written->read_position < RC3DS_FRAME_HEADER_SIZE)
        return false;
    uint8_t *frame = written->bytes + written->read_position;
    rc3ds_frame_header_decode(frame, &out->header);
    out->payload = frame + RC3DS_FRAME_HEADER_SIZE;
    written->read_position += RC3DS_FRAME_HEADER_SIZE + out->header.payload_length;
    if (!sealed)
        return true;
    if (!rc3ds_session_open(&test->session, frame, out->payload, out->header.payload_length))
        return false;
    out->header.payload_length -= RC3DS_FRAME_TAG_SIZE;
    return true;
}

static bool is_error(const response *reply, uint16_t code)
{
    rc3ds_error_response error = {0};
    return reply->header.type == RC3DS_TYPE_ERROR &&
           rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, reply->payload,
                                reply->header.payload_length, &error) == RC3DS_MESSAGE_OK &&
           error.code == code;
}

static void begin_session(fixture *test)
{
    rc3ds_session_begin_request begin = {
        .pairing_id = {test->client.id, RC3DS_PAIRING_ID_SIZE},
        .client_nonce = {test->client.client_nonce, RC3DS_SESSION_NONCE_SIZE},
    };
    send_message(test, &RC3DS_SESSION_BEGIN_REQUEST_LAYOUT, &begin, false);
}

static void send_proof(fixture *test, const uint8_t *proof, size_t size)
{
    rc3ds_session_proof_request request = {.proof = {proof, (uint32_t)size}};
    send_message(test, &RC3DS_SESSION_PROOF_REQUEST_LAYOUT, &request, false);
}

/* Runs the whole handshake as the client and leaves a sealed session. */
static void establish(fixture *test)
{
    response reply;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE];
    rc3ds_session_begin_response begun = {0};
    begin_session(test);
    next_response(test, &reply, false);
    rc3ds_message_decode(&RC3DS_SESSION_BEGIN_RESPONSE_LAYOUT, reply.payload,
                         reply.header.payload_length, &begun);
    memcpy(test->client.console_nonce, begun.console_nonce.data, RC3DS_SESSION_NONCE_SIZE);
    rc3ds_session_proof(&test->client, RC3DS_SESSION_CLIENT, proof);
    send_proof(test, proof, sizeof proof);
    next_response(test, &reply, false);
    rc3ds_session_start(&test->session, &test->client, RC3DS_SESSION_CLIENT);
}

static void before_a_session_only_hello_pairing_and_the_session_are_served(void)
{
    fixture test;
    response reply;
    rc3ds_hello_response hello = {0};
    start(&test);

    feed(&test, CUSTOM_TYPE, (const uint8_t *)"x", 1, false);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_NOT_PAIRED));
    feed(&test, RC3DS_TYPE_PING, (const uint8_t *)"\1\0\0\0", 4, false);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_NOT_PAIRED));
    CHECK(test.custom_calls == 0);

    feed(&test, RC3DS_TYPE_HELLO, (const uint8_t *)"\0\0", 2, false);
    CHECK(next_response(&test, &reply, false) && reply.header.type == RC3DS_TYPE_HELLO);
    CHECK(rc3ds_message_decode(&RC3DS_HELLO_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &hello) == RC3DS_MESSAGE_OK);
    CHECK(hello.console_id.length == 16);
    CHECK(test.open);
}

static void the_console_proves_the_key_with_the_hosts_values(void)
{
    fixture test;
    response reply;
    rc3ds_session_begin_response begun = {0};
    start(&test);

    begin_session(&test);

    CHECK(next_response(&test, &reply, false));
    CHECK(reply.header.type == RC3DS_TYPE_SESSION_BEGIN);
    CHECK(rc3ds_message_decode(&RC3DS_SESSION_BEGIN_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &begun) == RC3DS_MESSAGE_OK);
    CHECK(equals_hex(begun.console_nonce.data, begun.console_nonce.length,
                     "101112131415161718191a1b1c1d1e1f"));
    CHECK(equals_hex(begun.proof.data, begun.proof.length, CONSOLE_PROOF));
}

static void the_clients_proof_opens_a_sealed_session(void)
{
    fixture test;
    response reply;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE];
    start(&test);
    begin_session(&test);
    next_response(&test, &reply, false);
    from_hex(CLIENT_PROOF, proof, sizeof proof);

    send_proof(&test, proof, sizeof proof);

    CHECK(next_response(&test, &reply, false));
    CHECK(reply.header.type == RC3DS_TYPE_SESSION_PROOF && reply.header.payload_length == 0);
    for (uint8_t index = 0; index < RC3DS_SESSION_NONCE_SIZE; index++)
        test.client.console_nonce[index] = (uint8_t)(index + 16);
    rc3ds_session_start(&test.session, &test.client, RC3DS_SESSION_CLIENT);

    feed(&test, CUSTOM_TYPE, (const uint8_t *)"abc", 3, true);
    CHECK(test.custom_calls == 1);
    CHECK(next_response(&test, &reply, true));
    CHECK(reply.header.type == CUSTOM_TYPE && reply.header.payload_length == 4);
    CHECK(memcmp(reply.payload, "\3\0\0\0", 4) == 0);
    feed(&test, CUSTOM_TYPE, (const uint8_t *)"de", 2, true);
    CHECK(next_response(&test, &reply, true));
    CHECK(memcmp(reply.payload, "\2\0\0\0", 4) == 0);
    CHECK(test.open);
}

static void large_frames_are_opened_and_sealed_by_the_callers_runner(void)
{
    static uint8_t payload[LARGE];
    fixture test;
    response reply;
    start(&test);
    establish(&test);
    runs = 0;

    feed(&test, RC3DS_TYPE_MEMORY_READ, payload, 100, true);
    CHECK(next_response(&test, &reply, true) && runs == 0);

    memset(payload, 7, sizeof payload);
    feed(&test, RC3DS_TYPE_MEMORY_READ, payload, sizeof payload, true);
    CHECK(runs == 2);
    CHECK(next_response(&test, &reply, true) && reply.header.payload_length == sizeof payload);
    CHECK(memcmp(reply.payload, payload, sizeof payload) == 0);
}

static void an_altered_large_frame_closes_the_connection(void)
{
    static uint8_t payload[LARGE];
    fixture test;
    response reply;
    start(&test);
    establish(&test);

    feed(&test, RC3DS_TYPE_MEMORY_READ, payload, sizeof payload, true);
    CHECK(test.open && next_response(&test, &reply, true));
    test.session.send_key[0] ^= 1;
    feed(&test, RC3DS_TYPE_MEMORY_READ, payload, sizeof payload, true);

    CHECK(!test.open && !next_response(&test, &reply, true));
}

static void an_unknown_pairing_is_not_paired_and_may_try_again(void)
{
    fixture test;
    response reply;
    start(&test);
    test.client.id[0] ^= 1;

    begin_session(&test);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_NOT_PAIRED));
    CHECK(test.open);

    test.client.id[0] ^= 1;
    begin_session(&test);
    CHECK(next_response(&test, &reply, false) && reply.header.type == RC3DS_TYPE_SESSION_BEGIN);
}

static void a_wrong_proof_closes_the_connection(void)
{
    fixture test;
    response reply;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE];
    start(&test);
    begin_session(&test);
    next_response(&test, &reply, false);
    from_hex(CONSOLE_PROOF, proof, sizeof proof);

    send_proof(&test, proof, sizeof proof);

    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_NOT_PAIRED));
    CHECK(!test.open);
    CHECK(test.server.stage == RC3DS_SERVER_PLAIN);
}

static void the_handshake_runs_in_order_and_once(void)
{
    fixture test;
    response reply;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE] = {0};
    start(&test);

    send_proof(&test, proof, sizeof proof);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE));
    begin_session(&test);
    next_response(&test, &reply, false);
    begin_session(&test);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE));
    CHECK(test.lookups == 1);
}

static void values_of_the_wrong_size_are_refused(void)
{
    fixture test;
    response reply;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE + 1] = {0};
    start(&test);
    rc3ds_session_begin_request begin = {
        .pairing_id = {test.client.id, RC3DS_PAIRING_ID_SIZE - 1},
        .client_nonce = {test.client.client_nonce, RC3DS_SESSION_NONCE_SIZE},
    };

    send_message(&test, &RC3DS_SESSION_BEGIN_REQUEST_LAYOUT, &begin, false);
    CHECK(next_response(&test, &reply, false) &&
          is_error(&reply, RC3DS_ERROR_CODE_INVALID_ARGUMENT));
    CHECK(test.lookups == 0);

    begin_session(&test);
    next_response(&test, &reply, false);
    send_proof(&test, proof, sizeof proof);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_NOT_PAIRED));
    CHECK(!test.open);
}

static void a_plain_frame_in_a_session_closes_the_connection_unanswered(void)
{
    fixture test;
    start(&test);
    establish(&test);
    size_t answered = test.written.size;

    feed(&test, RC3DS_TYPE_HELLO, (const uint8_t *)"\0\0", 2, false);

    CHECK(!test.open);
    CHECK(test.written.size == answered);
}

static void a_replayed_or_altered_frame_closes_the_connection(void)
{
    fixture test;
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 1 + RC3DS_FRAME_TAG_SIZE];
    start(&test);
    establish(&test);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = CUSTOM_TYPE,
        .request_id = 9,
        .payload_length = 1 + RC3DS_FRAME_TAG_SIZE,
    };
    rc3ds_frame_header_encode(&header, frame);
    frame[RC3DS_FRAME_HEADER_SIZE] = 'x';
    rc3ds_session_seal(&test.session, frame, frame + RC3DS_FRAME_HEADER_SIZE, 1);
    uint8_t copy[sizeof frame];
    memcpy(copy, frame, sizeof frame);

    CHECK(rc3ds_server_feed(&test.server, frame, sizeof frame));
    CHECK(test.custom_calls == 1);
    CHECK(!rc3ds_server_feed(&test.server, copy, sizeof copy));
    CHECK(test.custom_calls == 1);

    start(&test);
    establish(&test);
    memcpy(frame, copy, sizeof copy);
    frame[8] ^= 1;
    CHECK(!rc3ds_server_feed(&test.server, frame, sizeof frame));
    CHECK(test.custom_calls == 0);
}

static void a_plain_frame_longer_than_a_message_closes_the_connection(void)
{
    fixture test;
    static uint8_t frame[RC3DS_FRAME_HEADER_SIZE + RC3DS_FRAME_MAX_PAYLOAD + 1];
    start(&test);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = RC3DS_TYPE_HELLO,
        .request_id = 9,
        .payload_length = RC3DS_FRAME_MAX_PAYLOAD + 1,
    };
    rc3ds_frame_header_encode(&header, frame);

    CHECK(!rc3ds_server_feed(&test.server, frame, sizeof frame));
    CHECK(test.written.size == 0);
}

static void ending_the_connection_wipes_the_session(void)
{
    fixture test;
    static const rc3ds_session ZERO;
    start(&test);
    establish(&test);

    rc3ds_server_end(&test.server);

    CHECK(memcmp(&test.server.session, &ZERO, sizeof ZERO) == 0);
    CHECK(test.server.stage == RC3DS_SERVER_PLAIN);
}

static void a_server_without_security_serves_in_clear(void)
{
    fixture test;
    response reply;
    start(&test);
    test.server.config.security.find_key = NULL;

    feed(&test, CUSTOM_TYPE, (const uint8_t *)"x", 1, false);
    CHECK(next_response(&test, &reply, false) && reply.header.type == CUSTOM_TYPE);
    begin_session(&test);
    CHECK(next_response(&test, &reply, false) && is_error(&reply, RC3DS_ERROR_CODE_UNKNOWN_TYPE));
}

int main(void)
{
    RUN(before_a_session_only_hello_pairing_and_the_session_are_served);
    RUN(the_console_proves_the_key_with_the_hosts_values);
    RUN(the_clients_proof_opens_a_sealed_session);
    RUN(large_frames_are_opened_and_sealed_by_the_callers_runner);
    RUN(an_altered_large_frame_closes_the_connection);
    RUN(an_unknown_pairing_is_not_paired_and_may_try_again);
    RUN(a_wrong_proof_closes_the_connection);
    RUN(the_handshake_runs_in_order_and_once);
    RUN(values_of_the_wrong_size_are_refused);
    RUN(a_plain_frame_in_a_session_closes_the_connection_unanswered);
    RUN(a_replayed_or_altered_frame_closes_the_connection);
    RUN(a_plain_frame_longer_than_a_message_closes_the_connection);
    RUN(ending_the_connection_wipes_the_session);
    RUN(a_server_without_security_serves_in_clear);
    return check_failures == 0 ? 0 : 1;
}
