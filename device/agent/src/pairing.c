#include "rc3ds/pairing.h"

#include "monocypher.h"
#include "rc3ds/messages.h"

#include <string.h>

enum { HASH_SIZE = 32, CODE_BYTES = 8, PRINTABLE_LOW = 0x20, PRINTABLE_HIGH = 0x7E };

static const char COMMITMENT_LABEL[] = "rc3ds pair commitment";
static const char CODE_LABEL[] = "rc3ds pair code";
static const char KEY_LABEL[] = "rc3ds pair key";
static const char ID_LABEL[] = "rc3ds pair id";

static void hash_label(crypto_blake2b_ctx *context, const char *label)
{
    crypto_blake2b_update(context, (const uint8_t *)label, strlen(label));
}

void rc3ds_pair_commitment(const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                           uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE])
{
    crypto_blake2b_ctx context;
    crypto_blake2b_init(&context, RC3DS_PAIR_COMMITMENT_SIZE);
    hash_label(&context, COMMITMENT_LABEL);
    crypto_blake2b_update(&context, host_public, RC3DS_PAIR_PUBLIC_SIZE);
    crypto_blake2b_final(&context, commitment);
}

uint32_t rc3ds_pair_code(const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                         const uint8_t console_public[RC3DS_PAIR_PUBLIC_SIZE])
{
    uint8_t hash[HASH_SIZE];
    crypto_blake2b_ctx context;
    crypto_blake2b_init(&context, sizeof hash);
    hash_label(&context, CODE_LABEL);
    crypto_blake2b_update(&context, host_public, RC3DS_PAIR_PUBLIC_SIZE);
    crypto_blake2b_update(&context, console_public, RC3DS_PAIR_PUBLIC_SIZE);
    crypto_blake2b_final(&context, hash);

    uint64_t number = 0;
    for (int index = CODE_BYTES - 1; index >= 0; index--)
        number = number << 8 | hash[index];
    return (uint32_t)(number % RC3DS_PAIR_CODE_MODULUS);
}

bool rc3ds_pair_derive(const uint8_t shared[RC3DS_PAIR_PUBLIC_SIZE],
                       const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                       const uint8_t console_public[RC3DS_PAIR_PUBLIC_SIZE],
                       uint8_t key[RC3DS_PAIRING_KEY_SIZE], uint8_t id[RC3DS_PAIRING_ID_SIZE])
{
    static const uint8_t ZERO[RC3DS_PAIR_PUBLIC_SIZE] = {0};
    if (crypto_verify32(shared, ZERO) == 0)
        return false;

    crypto_blake2b_ctx context;
    crypto_blake2b_keyed_init(&context, RC3DS_PAIRING_KEY_SIZE, shared, RC3DS_PAIR_PUBLIC_SIZE);
    hash_label(&context, KEY_LABEL);
    crypto_blake2b_update(&context, host_public, RC3DS_PAIR_PUBLIC_SIZE);
    crypto_blake2b_update(&context, console_public, RC3DS_PAIR_PUBLIC_SIZE);
    crypto_blake2b_final(&context, key);

    crypto_blake2b_init(&context, RC3DS_PAIRING_ID_SIZE);
    hash_label(&context, ID_LABEL);
    crypto_blake2b_update(&context, key, RC3DS_PAIRING_KEY_SIZE);
    crypto_blake2b_final(&context, id);
    return true;
}

static void forget_exchange(rc3ds_pairing_service *service)
{
    crypto_wipe(service->secret, sizeof service->secret);
    crypto_wipe(&service->pending, sizeof service->pending);
    service->stage = RC3DS_PAIRING_IDLE;
    service->server = NULL;
}

/* Keeps at most the host name's capacity, cut at a character boundary, and shows anything
   outside printable ASCII as '?', so a name cannot move the cursor or fake the code. */
static void keep_host_name(rc3ds_pairing_service *service, rc3ds_span name)
{
    uint32_t length = name.length;
    if (length > RC3DS_PAIRING_HOST_CAPACITY) {
        length = RC3DS_PAIRING_HOST_CAPACITY;
        while (length > 0 && (name.data[length] & 0xC0) == 0x80)
            length--;
    }
    memcpy(service->pending.host, name.data, length);
    service->pending.host_length = (uint8_t)length;
    for (uint32_t index = 0; index < length; index++) {
        uint8_t byte = name.data[index];
        service->host[index] = byte < PRINTABLE_LOW || byte > PRINTABLE_HIGH ? '?' : (char)byte;
    }
    service->host[length] = '\0';
}

static void handle_pair_begin(void *context, const rc3ds_request *request)
{
    rc3ds_pairing_service *service = context;
    const rc3ds_platform *platform = service->platform;
    rc3ds_pair_begin_request begin;

    if (!rc3ds_request_decode(request, &RC3DS_PAIR_BEGIN_REQUEST_LAYOUT, &begin))
        return;
    if (service->stage != RC3DS_PAIRING_IDLE) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "a pairing is in progress");
        return;
    }
    if (begin.commitment.length != RC3DS_PAIR_COMMITMENT_SIZE) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the commitment must be 32 bytes");
        return;
    }

    keep_host_name(service, begin.host);
    memcpy(service->commitment, begin.commitment.data, RC3DS_PAIR_COMMITMENT_SIZE);
    platform->random(platform->context, service->secret, sizeof service->secret);
    crypto_x25519_public_key(service->console_public, service->secret);
    service->stage = RC3DS_PAIRING_BEGUN;

    rc3ds_pair_begin_response response = {
        .console_public = {service->console_public, RC3DS_PAIR_PUBLIC_SIZE},
    };
    rc3ds_request_reply(request, &RC3DS_PAIR_BEGIN_RESPONSE_LAYOUT, &response);
}

static bool matches_commitment(const rc3ds_pairing_service *service, rc3ds_span host_public)
{
    uint8_t expected[RC3DS_PAIR_COMMITMENT_SIZE];
    if (host_public.length != RC3DS_PAIR_PUBLIC_SIZE)
        return false;
    rc3ds_pair_commitment(host_public.data, expected);
    return crypto_verify32(expected, service->commitment) == 0;
}

static void handle_pair_finish(void *context, const rc3ds_request *request)
{
    rc3ds_pairing_service *service = context;
    rc3ds_pair_finish_request finish;
    uint8_t shared[RC3DS_PAIR_PUBLIC_SIZE];

    if (!rc3ds_request_decode(request, &RC3DS_PAIR_FINISH_REQUEST_LAYOUT, &finish))
        return;
    if (service->stage != RC3DS_PAIRING_BEGUN) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no pairing has begun");
        return;
    }
    if (!matches_commitment(service, finish.host_public)) {
        forget_exchange(service);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the key does not match the commitment");
        return;
    }

    crypto_x25519(shared, service->secret, finish.host_public.data);
    bool derived = rc3ds_pair_derive(shared, finish.host_public.data, service->console_public,
                                     service->pending.key, service->pending.id);
    crypto_wipe(shared, sizeof shared);
    crypto_wipe(service->secret, sizeof service->secret);
    if (!derived) {
        forget_exchange(service);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "the key is not usable");
        return;
    }

    service->code = rc3ds_pair_code(finish.host_public.data, service->console_public);
    service->asked_at_ms = service->platform->now_ms(service->platform->context);
    service->server = request->server;
    service->request_id = request->id;
    service->stage = RC3DS_PAIRING_ASKING;
}

void rc3ds_pairing_init(rc3ds_pairing_service *service, const rc3ds_platform *platform,
                        const rc3ds_file_system *files)
{
    memset(service, 0, sizeof *service);
    service->platform = platform;
    service->files = files;
    service->routes[0] = (rc3ds_route){RC3DS_TYPE_PAIR_BEGIN, handle_pair_begin, service};
    service->routes[1] = (rc3ds_route){RC3DS_TYPE_PAIR_FINISH, handle_pair_finish, service};
}

bool rc3ds_pairing_question(const rc3ds_pairing_service *service, const char **host, uint32_t *code)
{
    if (service->stage != RC3DS_PAIRING_ASKING)
        return false;
    *host = service->host;
    *code = service->code;
    return true;
}

static rc3ds_platform_result write_file(const rc3ds_file_system *files, const char *path,
                                        const uint8_t *data, size_t size)
{
    files->make_directory(files->context, "/3ds");
    files->make_directory(files->context, RC3DS_PAIRING_DIRECTORY);
    rc3ds_platform_result result = files->write_begin(files->context, path);
    if (result != RC3DS_PLATFORM_OK)
        return result;
    result = files->write(files->context, data, size);
    if (result == RC3DS_PLATFORM_OK)
        return files->write_finish(files->context);
    files->write_abort(files->context);
    return result;
}

static size_t read_file(const rc3ds_file_system *files, const char *path, uint8_t *out,
                        size_t capacity)
{
    size_t read = 0;
    uint32_t file_size = 0;
    if (files->read(files->context, path, 0, out, capacity, &read, &file_size) !=
            RC3DS_PLATFORM_OK ||
        file_size != read)
        return 0;
    return read;
}

static rc3ds_platform_result load_console_id(rc3ds_pairing_service *service)
{
    if (service->has_console_id)
        return RC3DS_PLATFORM_OK;
    if (read_file(service->files, RC3DS_CONSOLE_ID_PATH, service->console_id,
                  RC3DS_CONSOLE_ID_SIZE) != RC3DS_CONSOLE_ID_SIZE) {
        service->platform->random(service->platform->context, service->console_id,
                                  RC3DS_CONSOLE_ID_SIZE);
        rc3ds_platform_result result = write_file(service->files, RC3DS_CONSOLE_ID_PATH,
                                                  service->console_id, RC3DS_CONSOLE_ID_SIZE);
        if (result != RC3DS_PLATFORM_OK)
            return result;
    }
    service->has_console_id = true;
    return RC3DS_PLATFORM_OK;
}

rc3ds_span rc3ds_pairing_console_id(rc3ds_pairing_service *service)
{
    if (load_console_id(service) != RC3DS_PLATFORM_OK)
        return (rc3ds_span){NULL, 0};
    return (rc3ds_span){service->console_id, RC3DS_CONSOLE_ID_SIZE};
}

static rc3ds_platform_result keep_pairing(const rc3ds_pairing_service *service)
{
    static uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];
    static rc3ds_pairings pairings;
    size_t size = read_file(service->files, RC3DS_PAIRINGS_PATH, file, sizeof file);
    rc3ds_pairings_decode(file, size, &pairings);
    rc3ds_pairings_add(&pairings, &service->pending);
    size = rc3ds_pairings_encode(&pairings, file);
    rc3ds_platform_result result = write_file(service->files, RC3DS_PAIRINGS_PATH, file, size);
    crypto_wipe(file, sizeof file);
    crypto_wipe(&pairings, sizeof pairings);
    return result;
}

static void reply_to_finish(rc3ds_pairing_service *service, bool accepted)
{
    rc3ds_request request = {
        .server = service->server,
        .type = RC3DS_TYPE_PAIR_FINISH,
        .id = service->request_id,
    };
    if (!accepted) {
        rc3ds_request_fail(&request, RC3DS_ERROR_CODE_PAIRING_DECLINED,
                           "the person at the console declined");
        return;
    }
    rc3ds_platform_result result = load_console_id(service);
    if (result == RC3DS_PLATFORM_OK)
        result = keep_pairing(service);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(&request, result, "could not keep the pairing");
        return;
    }
    rc3ds_pair_finish_response response = {
        .console_id = {service->console_id, RC3DS_CONSOLE_ID_SIZE},
    };
    rc3ds_request_reply(&request, &RC3DS_PAIR_FINISH_RESPONSE_LAYOUT, &response);
}

void rc3ds_pairing_answer(rc3ds_pairing_service *service, bool accepted)
{
    if (service->stage != RC3DS_PAIRING_ASKING)
        return;
    reply_to_finish(service, accepted);
    forget_exchange(service);
}

void rc3ds_pairing_tick(rc3ds_pairing_service *service)
{
    if (service->stage != RC3DS_PAIRING_ASKING)
        return;
    uint32_t now = service->platform->now_ms(service->platform->context);
    if (now - service->asked_at_ms >= RC3DS_PAIRING_ANSWER_MS)
        rc3ds_pairing_answer(service, false);
}

void rc3ds_pairing_connection_closed(rc3ds_pairing_service *service)
{
    forget_exchange(service);
}

static bool find_key(void *context, const uint8_t id[RC3DS_PAIRING_ID_SIZE],
                     uint8_t key[RC3DS_PAIRING_KEY_SIZE])
{
    const rc3ds_pairing_service *service = context;
    static uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];
    static rc3ds_pairings pairings;
    size_t size = read_file(service->files, RC3DS_PAIRINGS_PATH, file, sizeof file);
    rc3ds_pairings_decode(file, size, &pairings);
    const rc3ds_pairing *found = rc3ds_pairings_find(&pairings, id);
    if (found != NULL)
        memcpy(key, found->key, RC3DS_PAIRING_KEY_SIZE);
    crypto_wipe(file, sizeof file);
    crypto_wipe(&pairings, sizeof pairings);
    return found != NULL;
}

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    const rc3ds_platform *platform = ((const rc3ds_pairing_service *)context)->platform;
    platform->random(platform->context, out, size);
}

rc3ds_security rc3ds_pairing_security(rc3ds_pairing_service *service)
{
    return (rc3ds_security){service, find_key, random_bytes};
}

rc3ds_platform_result rc3ds_pairing_forget_all(const rc3ds_pairing_service *service)
{
    return service->files->remove(service->files->context, RC3DS_PAIRINGS_PATH);
}
