/* The pairing exchange on the console's side. The expected keys, code and id come from
   Python's cryptography and hashlib, the host's side, for the same secrets. */
#include "check.h"
#include "monocypher.h"
#include "rc3ds/messages.h"
#include "rc3ds/pairing.h"

#include <stdio.h>
#include <string.h>

enum { SINK_CAPACITY = 1024, FILE_SLOTS = 4, FILE_CAPACITY = 2048, PATH_CAPACITY = 64 };

static const uint32_t STORAGE_FAILURE = 0xC86044CD;

static const char HOST_SECRET[] =
    "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a";
static const char HOST_PUBLIC[] =
    "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a";
static const char CONSOLE_PUBLIC[] =
    "07a37cbc142093c8b755dc1b10e86cb426374ad16aa853ed0bdfc0b2b86d1c7c";
static const char COMMITMENT[] = "258111e6869aa50336f6bbd550d22df4a8b4f4b8edd1123163d78e7dee7c23ae";
static const char KEY[] = "830767a87815162f3cbcfa6b3ac5545c6e1283d934d1d46443ad78813821f901";
static const char ID[] = "ed0d9e9b271206b3ce4b09a9f1c51639";
static const uint32_t CODE = 258658;

typedef struct {
    char path[PATH_CAPACITY];
    uint8_t data[FILE_CAPACITY];
    size_t size;
} fake_file;

typedef struct {
    uint32_t now_ms;
    fake_file files[FILE_SLOTS];
    fake_file writing;
    rc3ds_platform_result finish_result;
    int removes;
} fake_console;

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
    size_t read_position;
} sink;

typedef struct {
    fake_console fake;
    rc3ds_platform platform;
    rc3ds_file_system files;
    rc3ds_pairing_service service;
    rc3ds_server server;
    sink written;
} fixture;

typedef struct {
    rc3ds_frame_header header;
    const uint8_t *payload;
} response;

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

static uint32_t fake_now(void *context)
{
    return ((fake_console *)context)->now_ms;
}

static void fake_random(void *context, uint8_t *out, size_t size)
{
    (void)context;
    for (size_t index = 0; index < size; index++)
        out[index] = (uint8_t)(index + 1);
}

static fake_file *find_file(fake_console *fake, const char *path)
{
    for (int slot = 0; slot < FILE_SLOTS; slot++) {
        if (strcmp(fake->files[slot].path, path) == 0)
            return &fake->files[slot];
    }
    return NULL;
}

static rc3ds_platform_result fake_write_begin(void *context, const char *path)
{
    fake_console *fake = context;
    memset(&fake->writing, 0, sizeof fake->writing);
    snprintf(fake->writing.path, sizeof fake->writing.path, "%s", path);
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_write(void *context, const uint8_t *data, size_t size)
{
    fake_console *fake = context;
    memcpy(fake->writing.data + fake->writing.size, data, size);
    fake->writing.size += size;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_write_finish(void *context)
{
    fake_console *fake = context;
    if (fake->finish_result != RC3DS_PLATFORM_OK)
        return fake->finish_result;
    fake_file *file = find_file(fake, fake->writing.path);
    if (file == NULL)
        file = find_file(fake, "");
    *file = fake->writing;
    return RC3DS_PLATFORM_OK;
}

static void fake_write_abort(void *context)
{
    (void)context;
}

static rc3ds_platform_result fake_read(void *context, const char *path, uint32_t offset,
                                       uint8_t *out, size_t capacity, size_t *read,
                                       uint32_t *file_size)
{
    const fake_file *file = find_file(context, path);
    if (file == NULL || offset != 0)
        return STORAGE_FAILURE;
    *read = file->size < capacity ? file->size : capacity;
    *file_size = (uint32_t)file->size;
    memcpy(out, file->data, *read);
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_remove(void *context, const char *path)
{
    fake_console *fake = context;
    fake_file *file = find_file(fake, path);
    if (file == NULL)
        return STORAGE_FAILURE;
    memset(file, 0, sizeof *file);
    fake->removes++;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_make_directory(void *context, const char *path)
{
    (void)context;
    (void)path;
    return RC3DS_PLATFORM_OK;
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

static void start(fixture *test)
{
    static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];

    memset(test, 0, sizeof *test);
    test->platform = (rc3ds_platform){
        .context = &test->fake,
        .now_ms = fake_now,
        .random = fake_random,
    };
    test->files = (rc3ds_file_system){
        .context = &test->fake,
        .write_begin = fake_write_begin,
        .write = fake_write,
        .write_finish = fake_write_finish,
        .write_abort = fake_write_abort,
        .read = fake_read,
        .remove = fake_remove,
        .make_directory = fake_make_directory,
    };
    rc3ds_pairing_init(&test->service, &test->platform, &test->files);
    rc3ds_server_config config = {
        .routes = test->service.routes,
        .route_count = RC3DS_PAIRING_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = &test->written,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&test->server, &config);
}

static void send_request(fixture *test, const rc3ds_layout *layout, const void *message)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 256];
    size_t payload_length = 0;

    rc3ds_message_encode(layout, message, frame + RC3DS_FRAME_HEADER_SIZE, 256, &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = layout->message_type,
        .request_id = 7,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + payload_length);
}

static bool has_reply(const fixture *test)
{
    return test->written.read_position < test->written.size;
}

static response next_reply(fixture *test)
{
    sink *written = &test->written;
    response reply = {0};
    rc3ds_frame_header_decode(written->bytes + written->read_position, &reply.header);
    reply.payload = written->bytes + written->read_position + RC3DS_FRAME_HEADER_SIZE;
    written->read_position += RC3DS_FRAME_HEADER_SIZE + reply.header.payload_length;
    return reply;
}

static bool is_error(const response *reply, uint16_t code, uint32_t platform_result)
{
    rc3ds_error_response error = {0};
    return reply->header.type == RC3DS_TYPE_ERROR && reply->header.request_id == 7 &&
           rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, reply->payload,
                                reply->header.payload_length, &error) == RC3DS_MESSAGE_OK &&
           error.code == code && error.platform_result == platform_result;
}

static response begin_with(fixture *test, const char *host, const uint8_t *commitment,
                           size_t commitment_size)
{
    rc3ds_pair_begin_request request = {
        .host = {(const uint8_t *)host, (uint32_t)strlen(host)},
        .commitment = {commitment, (uint32_t)commitment_size},
    };
    send_request(test, &RC3DS_PAIR_BEGIN_REQUEST_LAYOUT, &request);
    return next_reply(test);
}

static response begin(fixture *test)
{
    uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE];
    from_hex(COMMITMENT, commitment, sizeof commitment);
    return begin_with(test, "laptop", commitment, sizeof commitment);
}

static void finish_with(fixture *test, const uint8_t *host_public, size_t size)
{
    rc3ds_pair_finish_request request = {.host_public = {host_public, (uint32_t)size}};
    send_request(test, &RC3DS_PAIR_FINISH_REQUEST_LAYOUT, &request);
}

static void finish(fixture *test)
{
    uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE];
    from_hex(HOST_PUBLIC, host_public, sizeof host_public);
    finish_with(test, host_public, sizeof host_public);
}

static void both_sides_derive_what_python_derives(void)
{
    uint8_t host_secret[32], host_public[32], console_secret[32], console_public[32];
    uint8_t commitment[32], shared[32], key[32], id[16];
    from_hex(HOST_SECRET, host_secret, sizeof host_secret);
    fake_random(NULL, console_secret, sizeof console_secret);
    crypto_x25519_public_key(host_public, host_secret);
    crypto_x25519_public_key(console_public, console_secret);
    crypto_x25519(shared, host_secret, console_public);

    rc3ds_pair_commitment(host_public, commitment);

    CHECK(equals_hex(host_public, HOST_PUBLIC));
    CHECK(equals_hex(console_public, CONSOLE_PUBLIC));
    CHECK(equals_hex(commitment, COMMITMENT));
    CHECK(rc3ds_pair_code(host_public, console_public) == CODE);
    CHECK(rc3ds_pair_derive(shared, host_public, console_public, key, id));
    CHECK(equals_hex(key, KEY));
    CHECK(equals_hex(id, ID));
}

static void the_console_answers_begin_with_its_public_key(void)
{
    fixture test;
    rc3ds_pair_begin_response answer = {0};
    start(&test);

    response reply = begin(&test);

    CHECK(reply.header.type == RC3DS_TYPE_PAIR_BEGIN);
    CHECK(rc3ds_message_decode(&RC3DS_PAIR_BEGIN_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &answer) == RC3DS_MESSAGE_OK);
    CHECK(answer.console_public.length == RC3DS_PAIR_PUBLIC_SIZE);
    CHECK(equals_hex(answer.console_public.data, CONSOLE_PUBLIC));
}

static void finish_waits_for_the_person_and_shows_the_code(void)
{
    fixture test;
    const char *host = NULL;
    uint32_t code = 0;
    start(&test);
    begin(&test);
    CHECK(!rc3ds_pairing_question(&test.service, &host, &code));

    finish(&test);

    CHECK(!has_reply(&test));
    CHECK(rc3ds_pairing_question(&test.service, &host, &code));
    CHECK(strcmp(host, "laptop") == 0);
    CHECK(code == CODE);
}

static void accepting_keeps_the_pairing_and_replies_with_the_console_id(void)
{
    fixture test;
    rc3ds_pair_finish_response answer = {0};
    rc3ds_pairings kept;
    start(&test);
    begin(&test);
    finish(&test);

    rc3ds_pairing_answer(&test.service, true);

    response reply = next_reply(&test);
    CHECK(reply.header.type == RC3DS_TYPE_PAIR_FINISH && reply.header.request_id == 7);
    CHECK(rc3ds_message_decode(&RC3DS_PAIR_FINISH_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &answer) == RC3DS_MESSAGE_OK);
    CHECK(answer.console_id.length == RC3DS_CONSOLE_ID_SIZE);
    CHECK(equals_hex(answer.console_id.data, "0102030405060708090a0b0c0d0e0f10"));
    const fake_file *id_file = find_file(&test.fake, RC3DS_CONSOLE_ID_PATH);
    CHECK(id_file != NULL && id_file->size == RC3DS_CONSOLE_ID_SIZE);
    const fake_file *file = find_file(&test.fake, RC3DS_PAIRINGS_PATH);
    CHECK(file != NULL && rc3ds_pairings_decode(file->data, file->size, &kept));
    CHECK(kept.count == 1);
    CHECK(equals_hex(kept.entries[0].id, ID));
    CHECK(equals_hex(kept.entries[0].key, KEY));
    CHECK(kept.entries[0].host_length == 6 && memcmp(kept.entries[0].host, "laptop", 6) == 0);
    const char *host = NULL;
    uint32_t code = 0;
    CHECK(!rc3ds_pairing_question(&test.service, &host, &code));
}

static void a_second_pairing_keeps_the_console_id_and_the_first_host(void)
{
    fixture test;
    rc3ds_pairings kept;
    rc3ds_pair_finish_response answer = {0};
    start(&test);
    fake_file *id_file = &test.fake.files[0];
    snprintf(id_file->path, sizeof id_file->path, "%s", RC3DS_CONSOLE_ID_PATH);
    memset(id_file->data, 0xAB, RC3DS_CONSOLE_ID_SIZE);
    id_file->size = RC3DS_CONSOLE_ID_SIZE;
    begin(&test);
    finish(&test);
    rc3ds_pairing_answer(&test.service, true);
    next_reply(&test);
    fake_file *file = find_file(&test.fake, RC3DS_PAIRINGS_PATH);
    rc3ds_pairings_decode(file->data, file->size, &kept);
    kept.entries[0].id[0] ^= 1;
    file->size = rc3ds_pairings_encode(&kept, file->data);

    begin(&test);
    finish(&test);
    rc3ds_pairing_answer(&test.service, true);

    response reply = next_reply(&test);
    CHECK(rc3ds_message_decode(&RC3DS_PAIR_FINISH_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &answer) == RC3DS_MESSAGE_OK);
    CHECK(equals_hex(answer.console_id.data, "abababababababababababababababab"));
    CHECK(rc3ds_pairings_decode(file->data, file->size, &kept));
    CHECK(kept.count == 2);
    CHECK(equals_hex(kept.entries[1].id, ID));
}

static void the_console_id_is_made_once_and_kept(void)
{
    fixture test;
    start(&test);

    rc3ds_span first = rc3ds_pairing_console_id(&test.service);
    const fake_file *id_file = find_file(&test.fake, RC3DS_CONSOLE_ID_PATH);
    CHECK(first.length == RC3DS_CONSOLE_ID_SIZE);
    CHECK(id_file != NULL && memcmp(id_file->data, first.data, RC3DS_CONSOLE_ID_SIZE) == 0);
    CHECK(rc3ds_pairing_console_id(&test.service).data == first.data);
    uint8_t announced[RC3DS_CONSOLE_ID_SIZE];
    memcpy(announced, first.data, sizeof announced);
    memset(find_file(&test.fake, RC3DS_CONSOLE_ID_PATH)->data, 0xEE, RC3DS_CONSOLE_ID_SIZE);
    CHECK(memcmp(rc3ds_pairing_console_id(&test.service).data, announced, sizeof announced) == 0);

    test.fake.finish_result = STORAGE_FAILURE;
    rc3ds_pairing_init(&test.service, &test.platform, &test.files);
    memset(&test.fake.files, 0, sizeof test.fake.files);
    CHECK(rc3ds_pairing_console_id(&test.service).length == 0);
}

static void the_security_finds_the_keys_of_kept_pairings(void)
{
    fixture test;
    uint8_t id[RC3DS_PAIRING_ID_SIZE], key[RC3DS_PAIRING_KEY_SIZE];
    start(&test);
    rc3ds_security security = rc3ds_pairing_security(&test.service);
    from_hex(ID, id, sizeof id);
    CHECK(!security.find_key(security.context, id, key));

    begin(&test);
    finish(&test);
    rc3ds_pairing_answer(&test.service, true);

    CHECK(security.find_key(security.context, id, key));
    CHECK(equals_hex(key, KEY));
    id[0] ^= 1;
    CHECK(!security.find_key(security.context, id, key));
    uint8_t nonce[4] = {0};
    security.random(security.context, nonce, sizeof nonce);
    CHECK(memcmp(nonce, "\1\2\3\4", 4) == 0);
}

static void declining_keeps_nothing(void)
{
    fixture test;
    start(&test);
    begin(&test);
    finish(&test);

    rc3ds_pairing_answer(&test.service, false);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_PAIRING_DECLINED, 0));
    CHECK(find_file(&test.fake, RC3DS_PAIRINGS_PATH) == NULL);
}

static void nobody_answering_for_a_minute_declines(void)
{
    fixture test;
    start(&test);
    test.fake.now_ms = 0xFFFFFF00u;
    begin(&test);
    finish(&test);

    test.fake.now_ms += RC3DS_PAIRING_ANSWER_MS - 1;
    rc3ds_pairing_tick(&test.service);
    CHECK(!has_reply(&test));
    test.fake.now_ms += 1;
    rc3ds_pairing_tick(&test.service);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_PAIRING_DECLINED, 0));
    CHECK(find_file(&test.fake, RC3DS_PAIRINGS_PATH) == NULL);
}

static void a_key_that_does_not_match_the_commitment_is_refused(void)
{
    fixture test;
    uint8_t other[RC3DS_PAIR_PUBLIC_SIZE];
    const char *host = NULL;
    uint32_t code = 0;
    start(&test);
    begin(&test);
    from_hex(HOST_PUBLIC, other, sizeof other);
    other[5] ^= 1;

    finish_with(&test, other, sizeof other);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_ARGUMENT, 0));
    CHECK(!rc3ds_pairing_question(&test.service, &host, &code));
    finish(&test);
    reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
}

static void a_key_of_low_order_is_refused(void)
{
    fixture test;
    uint8_t zero[RC3DS_PAIR_PUBLIC_SIZE] = {0};
    uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE];
    start(&test);
    rc3ds_pair_commitment(zero, commitment);
    begin_with(&test, "laptop", commitment, sizeof commitment);

    finish_with(&test, zero, sizeof zero);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_ARGUMENT, 0));
}

static void sizes_other_than_32_bytes_are_refused(void)
{
    fixture test;
    uint8_t bytes[RC3DS_PAIR_PUBLIC_SIZE + 1] = {0};
    start(&test);

    response reply = begin_with(&test, "laptop", bytes, sizeof bytes);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_ARGUMENT, 0));

    begin(&test);
    finish_with(&test, bytes, sizeof bytes);
    reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_ARGUMENT, 0));
}

static void one_pairing_runs_at_a_time(void)
{
    fixture test;
    start(&test);
    begin(&test);

    response reply = begin(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));

    finish(&test);
    reply = begin(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
}

static void finish_without_begin_is_refused(void)
{
    fixture test;
    start(&test);

    finish(&test);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
}

static void a_closed_connection_ends_the_question(void)
{
    fixture test;
    const char *host = NULL;
    uint32_t code = 0;
    start(&test);
    begin(&test);
    finish(&test);

    rc3ds_pairing_connection_closed(&test.service);
    rc3ds_pairing_answer(&test.service, true);

    CHECK(!rc3ds_pairing_question(&test.service, &host, &code));
    CHECK(!has_reply(&test));
    CHECK(find_file(&test.fake, RC3DS_PAIRINGS_PATH) == NULL);
    CHECK(begin(&test).header.type == RC3DS_TYPE_PAIR_BEGIN);
}

static void the_host_name_is_shown_printable_and_cut_to_its_capacity(void)
{
    fixture test;
    const char *host = NULL;
    uint32_t code = 0;
    uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE];
    from_hex(COMMITMENT, commitment, sizeof commitment);
    start(&test);

    begin_with(&test, "\x1b[2J code 000 000\n", commitment, sizeof commitment);
    finish(&test);
    CHECK(rc3ds_pairing_question(&test.service, &host, &code));
    CHECK(strcmp(host, "?[2J code 000 000?") == 0);
    rc3ds_pairing_connection_closed(&test.service);

    /* 31 ASCII bytes, then a two-byte character that would end past the capacity. */
    begin_with(&test, "abcdefghijklmnopqrstuvwxyz01234\xc3\xb1", commitment, sizeof commitment);
    finish(&test);
    CHECK(rc3ds_pairing_question(&test.service, &host, &code));
    CHECK(strcmp(host, "abcdefghijklmnopqrstuvwxyz01234") == 0);
    CHECK(test.service.pending.host_length == 31);
}

static void a_storage_failure_reaches_the_host(void)
{
    fixture test;
    start(&test);
    begin(&test);
    finish(&test);
    test.fake.finish_result = STORAGE_FAILURE;

    rc3ds_pairing_answer(&test.service, true);

    response reply = next_reply(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, STORAGE_FAILURE));
}

static void forgetting_deletes_every_pairing(void)
{
    fixture test;
    start(&test);
    begin(&test);
    finish(&test);
    rc3ds_pairing_answer(&test.service, true);

    CHECK(rc3ds_pairing_forget_all(&test.service) == RC3DS_PLATFORM_OK);

    CHECK(find_file(&test.fake, RC3DS_PAIRINGS_PATH) == NULL);
    CHECK(find_file(&test.fake, RC3DS_CONSOLE_ID_PATH) != NULL);
}

int main(void)
{
    RUN(both_sides_derive_what_python_derives);
    RUN(the_console_answers_begin_with_its_public_key);
    RUN(finish_waits_for_the_person_and_shows_the_code);
    RUN(accepting_keeps_the_pairing_and_replies_with_the_console_id);
    RUN(a_second_pairing_keeps_the_console_id_and_the_first_host);
    RUN(the_console_id_is_made_once_and_kept);
    RUN(the_security_finds_the_keys_of_kept_pairings);
    RUN(declining_keeps_nothing);
    RUN(nobody_answering_for_a_minute_declines);
    RUN(a_key_that_does_not_match_the_commitment_is_refused);
    RUN(a_key_of_low_order_is_refused);
    RUN(sizes_other_than_32_bytes_are_refused);
    RUN(one_pairing_runs_at_a_time);
    RUN(finish_without_begin_is_refused);
    RUN(a_closed_connection_ends_the_question);
    RUN(the_host_name_is_shown_printable_and_cut_to_its_capacity);
    RUN(a_storage_failure_reaches_the_host);
    RUN(forgetting_deletes_every_pairing);
    return check_failures == 0 ? 0 : 1;
}
