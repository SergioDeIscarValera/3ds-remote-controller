#include "check.h"
#include "rc3ds/crc32.h"
#include "rc3ds/live.h"

#include <string.h>

enum {
    SINK_CAPACITY = 0x400,
    REQUEST_CAPACITY = 128,
    CODE = 0x00100000,
    HEAP = 0x08000000,
    AREA_SIZE = 64,
    RESERVED = HEAP + 32,
};

/* A game with 64 bytes of code, which it cannot write, and 64 bytes of heap. */
typedef struct {
    uint8_t code[AREA_SIZE];
    uint8_t heap[AREA_SIZE];
    rc3ds_live_result outcome;
    uint32_t reserved;
    int resumes;
    uint32_t starts;
    rc3ds_live_restart restart;
} fake_game;

typedef struct {
    fake_game game;
    rc3ds_live live;
    rc3ds_route routes[RC3DS_LIVE_ROUTE_COUNT];
    rc3ds_server server;
    uint8_t written[SINK_CAPACITY];
    size_t written_size;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
} fixture;

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    fixture *test = context;
    if (test->written_size + size > sizeof test->written)
        return false;
    memcpy(test->written + test->written_size, data, size);
    test->written_size += size;
    return true;
}

static uint8_t *area(uint8_t *bytes, uint32_t start, uint32_t address, uint32_t size)
{
    bool inside =
        address >= start && address - start <= AREA_SIZE && size <= AREA_SIZE - (address - start);
    return inside ? bytes + (address - start) : NULL;
}

static const void *reach(void *context, uint32_t address, uint32_t size)
{
    fake_game *game = context;
    uint8_t *found = area(game->heap, HEAP, address, size);
    return found != NULL ? found : area(game->code, CODE, address, size);
}

static bool write_heap(void *context, uint32_t address, rc3ds_span data)
{
    fake_game *game = context;
    uint8_t *target = area(game->heap, HEAP, address, data.length);
    if (target != NULL)
        memcpy(target, data.data, data.length);
    return target != NULL;
}

static uint32_t reserve(void *context, uint32_t size)
{
    fake_game *game = context;
    game->reserved = size;
    return size <= AREA_SIZE / 2 ? RESERVED : 0;
}

static rc3ds_live_result patch(void *context, rc3ds_span copies)
{
    fake_game *game = context;
    if (game->outcome != RC3DS_LIVE_DONE)
        return game->outcome;
    for (uint32_t index = 0; index < rc3ds_live_copy_count(copies); index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        uint8_t *target = area(game->code, CODE, copy.target, copy.size);
        const void *source = reach(game, copy.source, copy.size);
        if (target == NULL || source == NULL)
            return RC3DS_LIVE_UNREACHABLE;
        memcpy(target, source, copy.size);
    }
    return RC3DS_LIVE_DONE;
}

static rc3ds_live_frame frame(void *context)
{
    (void)context;
    return (rc3ds_live_frame){.loop = CODE + 8, .stack = HEAP, .stack_size = 16};
}

static rc3ds_live_result resume(void *context)
{
    fake_game *game = context;
    game->resumes++;
    return game->outcome;
}

static rc3ds_live_result restart(void *context, const rc3ds_live_restart *wanted)
{
    fake_game *game = context;
    game->restart = *wanted;
    game->starts++;
    return game->outcome;
}

static uint32_t starts(void *context)
{
    const fake_game *game = context;
    return game->starts;
}

static void start(fixture *test)
{
    memset(test, 0, sizeof *test);
    for (uint8_t index = 0; index < AREA_SIZE; index++) {
        test->game.code[index] = index;
        test->game.heap[index] = (uint8_t)(0x80 + index);
    }
    rc3ds_live_port port = {
        .context = &test->game,
        .run = 0x1122334455667788u,
        .islands = CODE + 0x1000,
        .islands_size = 0x1000,
        .reach = reach,
        .write = write_heap,
        .reserve = reserve,
        .patch = patch,
        .frame = frame,
        .resume = resume,
        .restart = restart,
        .starts = starts,
    };
    rc3ds_live_init(&test->live, &port);
    rc3ds_live_routes(&test->live, test->routes);
    rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE},
        .routes = test->routes,
        .route_count = RC3DS_LIVE_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = test,
        .incoming = test->incoming,
        .outgoing = test->outgoing,
    };
    rc3ds_server_init(&test->server, &server);
}

/* Sends one request and returns the reply's header; its payload stays in test->written. */
static rc3ds_frame_header exchange(fixture *test, uint16_t type, const rc3ds_layout *layout,
                                   const void *message)
{
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE + REQUEST_CAPACITY];
    size_t payload_length = 0;
    rc3ds_frame_header reply = {0};

    if (layout != NULL)
        rc3ds_message_encode(layout, message, bytes + RC3DS_FRAME_HEADER_SIZE, REQUEST_CAPACITY,
                             &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = type,
        .request_id = 3,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, bytes);
    test->written_size = 0;
    rc3ds_server_feed(&test->server, bytes, RC3DS_FRAME_HEADER_SIZE + payload_length);
    rc3ds_frame_header_decode(test->written, &reply);
    return reply;
}

static bool decode(const fixture *test, const rc3ds_frame_header *reply, const rc3ds_layout *layout,
                   void *response)
{
    return reply->type != RC3DS_TYPE_ERROR &&
           rc3ds_message_decode(layout, test->written + RC3DS_FRAME_HEADER_SIZE,
                                reply->payload_length, response) == RC3DS_MESSAGE_OK;
}

static uint16_t error_code(const fixture *test, const rc3ds_frame_header *reply)
{
    rc3ds_error_response error = {0};
    if (reply->type == RC3DS_TYPE_ERROR)
        rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, test->written + RC3DS_FRAME_HEADER_SIZE,
                             reply->payload_length, &error);
    return error.code;
}

static rc3ds_frame_header read_memory(fixture *test, uint32_t address, uint32_t length)
{
    rc3ds_memory_read_request read = {.address = address, .length = length};
    return exchange(test, RC3DS_TYPE_MEMORY_READ, &RC3DS_MEMORY_READ_REQUEST_LAYOUT, &read);
}

static rc3ds_frame_header write_memory(fixture *test, uint32_t address, const char *text)
{
    rc3ds_memory_write_request write = {.address = address,
                                        .data = {(const uint8_t *)text, (uint32_t)strlen(text)}};
    return exchange(test, RC3DS_TYPE_MEMORY_WRITE, &RC3DS_MEMORY_WRITE_REQUEST_LAYOUT, &write);
}

static rc3ds_frame_header reserve_memory(fixture *test, uint32_t size)
{
    rc3ds_memory_reserve_request wanted = {.size = size};
    return exchange(test, RC3DS_TYPE_MEMORY_RESERVE, &RC3DS_MEMORY_RESERVE_REQUEST_LAYOUT, &wanted);
}

static size_t put_copy(uint8_t *out, rc3ds_memory_copy copy)
{
    size_t size = 0;
    rc3ds_message_encode(&RC3DS_MEMORY_COPY_LAYOUT, &copy, out, RC3DS_MEMORY_COPY_SIZE, &size);
    return size;
}

static rc3ds_frame_header patch_memory(fixture *test, rc3ds_span copies)
{
    rc3ds_memory_patch_request request = {.copies = copies};
    return exchange(test, RC3DS_TYPE_MEMORY_PATCH, &RC3DS_MEMORY_PATCH_REQUEST_LAYOUT, &request);
}

static void the_info_tells_the_run_the_islands_and_the_loop(void)
{
    static fixture test;
    rc3ds_live_info_response info;
    start(&test);
    reserve_memory(&test, 20);

    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_LIVE_INFO, NULL, NULL);

    CHECK(decode(&test, &reply, &RC3DS_LIVE_INFO_RESPONSE_LAYOUT, &info));
    CHECK(info.run == 0x1122334455667788u);
    CHECK(info.islands == CODE + 0x1000 && info.islands_size == 0x1000);
    CHECK(info.reserved == 20);
    CHECK(info.loop == CODE + 8 && info.stack == HEAP && info.stack_size == 16);
    CHECK(info.starts == 0);
}

static void memory_reads_as_it_is_and_only_where_it_is(void)
{
    static fixture test;
    rc3ds_memory_read_response read;
    start(&test);

    rc3ds_frame_header reply = read_memory(&test, CODE + 4, 3);
    CHECK(decode(&test, &reply, &RC3DS_MEMORY_READ_RESPONSE_LAYOUT, &read));
    CHECK(read.data.length == 3 && memcmp(read.data.data, "\x04\x05\x06", 3) == 0);

    reply = read_memory(&test, CODE + AREA_SIZE - 1, 2);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    reply = read_memory(&test, CODE, RC3DS_FRAME_MAX_PAYLOAD + 1);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void a_write_reaches_what_the_game_may_write(void)
{
    static fixture test;
    start(&test);

    rc3ds_frame_header reply = write_memory(&test, HEAP + 2, "new");
    CHECK(reply.type == RC3DS_TYPE_MEMORY_WRITE);
    CHECK(memcmp(test.game.heap, "\x80\x81new\x85", 6) == 0);

    reply = write_memory(&test, CODE, "new");
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(test.game.code[0] == 0);
}

static void a_digest_is_the_crc32_of_the_range(void)
{
    static fixture test;
    rc3ds_memory_digest_response digest;
    rc3ds_memory_digest_request range = {.address = CODE, .length = AREA_SIZE};
    start(&test);

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_MEMORY_DIGEST, &RC3DS_MEMORY_DIGEST_REQUEST_LAYOUT, &range);
    CHECK(decode(&test, &reply, &RC3DS_MEMORY_DIGEST_RESPONSE_LAYOUT, &digest));
    CHECK(digest.crc32 == rc3ds_crc32(test.game.code, AREA_SIZE));

    range.address = 0;
    reply = exchange(&test, RC3DS_TYPE_MEMORY_DIGEST, &RC3DS_MEMORY_DIGEST_REQUEST_LAYOUT, &range);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void memory_is_reserved_until_the_heap_has_no_room(void)
{
    static fixture test;
    rc3ds_memory_reserve_response reserved;
    start(&test);

    rc3ds_frame_header reply = reserve_memory(&test, 16);
    CHECK(decode(&test, &reply, &RC3DS_MEMORY_RESERVE_RESPONSE_LAYOUT, &reserved));
    CHECK(reserved.address == RESERVED && test.game.reserved == 16);

    reply = reserve_memory(&test, AREA_SIZE);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_OPERATION_FAILED);
    reply = reserve_memory(&test, 0);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_OPERATION_FAILED);
}

static void a_patch_makes_every_copy(void)
{
    static fixture test;
    uint8_t copies[2 * RC3DS_MEMORY_COPY_SIZE];
    start(&test);
    size_t size = put_copy(copies, (rc3ds_memory_copy){CODE, HEAP, 4});
    size += put_copy(copies + size, (rc3ds_memory_copy){CODE + 8, HEAP + 8, 1});

    rc3ds_frame_header reply = patch_memory(&test, (rc3ds_span){copies, (uint32_t)size});

    CHECK(size == sizeof copies && reply.type == RC3DS_TYPE_MEMORY_PATCH);
    CHECK(memcmp(test.game.code, "\x80\x81\x82\x83\x04\x05\x06\x07\x88\x09", 10) == 0);
}

static void a_patch_that_cannot_be_made_is_refused_with_the_reason(void)
{
    static fixture test;
    uint8_t copies[RC3DS_MEMORY_COPY_SIZE];
    start(&test);
    put_copy(copies, (rc3ds_memory_copy){0, HEAP, 4});

    rc3ds_frame_header reply = patch_memory(&test, (rc3ds_span){copies, sizeof copies});
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    reply = patch_memory(&test, (rc3ds_span){copies, sizeof copies - 1});
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_MALFORMED_PAYLOAD);
    test.game.outcome = RC3DS_LIVE_NO_FRAME;
    reply = patch_memory(&test, (rc3ds_span){copies, sizeof copies});
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_OPERATION_FAILED);
}

static void a_game_resumes_only_after_a_crash_it_can_leave(void)
{
    static fixture test;
    start(&test);

    CHECK(exchange(&test, RC3DS_TYPE_CRASH_RESUME, NULL, NULL).type == RC3DS_TYPE_CRASH_RESUME);
    CHECK(test.game.resumes == 1);
    test.game.outcome = RC3DS_LIVE_NOT_CRASHED;
    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_CRASH_RESUME, NULL, NULL);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_STATE);
    test.game.outcome = RC3DS_LIVE_CANNOT_RESUME;
    reply = exchange(&test, RC3DS_TYPE_CRASH_RESUME, NULL, NULL);
    CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_STATE);
}

static void a_restart_takes_its_lists_from_the_games_memory(void)
{
    static fixture test;
    rc3ds_live_info_response info;
    rc3ds_game_restart_request wanted = {
        .copies = HEAP,
        .copy_count = 2,
        .constructors = HEAP + 2 * RC3DS_MEMORY_COPY_SIZE,
        .constructor_count = 1,
        .paused = 1,
    };
    start(&test);
    put_copy(test.game.heap + RC3DS_MEMORY_COPY_SIZE, (rc3ds_memory_copy){CODE, 0, 9});

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_GAME_RESTART, &RC3DS_GAME_RESTART_REQUEST_LAYOUT, &wanted);

    const rc3ds_live_restart *restart = &test.game.restart;
    CHECK(reply.type == RC3DS_TYPE_GAME_RESTART);
    CHECK(rc3ds_live_copy_count(restart->copies) == 2);
    CHECK(rc3ds_live_copy_at(restart->copies, 1).size == 9);
    CHECK((const uint8_t *)restart->constructors == test.game.heap + 2 * RC3DS_MEMORY_COPY_SIZE);
    CHECK(restart->constructor_count == 1 && restart->paused);
    reply = exchange(&test, RC3DS_TYPE_LIVE_INFO, NULL, NULL);
    CHECK(decode(&test, &reply, &RC3DS_LIVE_INFO_RESPONSE_LAYOUT, &info) && info.starts == 1);
}

static void a_restart_needs_no_lists(void)
{
    static fixture test;
    rc3ds_game_restart_request wanted = {0};
    start(&test);

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_GAME_RESTART, &RC3DS_GAME_RESTART_REQUEST_LAYOUT, &wanted);

    CHECK(reply.type == RC3DS_TYPE_GAME_RESTART && test.game.starts == 1);
    CHECK(test.game.restart.copies.length == 0 && !test.game.restart.paused);
}

static void a_restart_with_a_list_outside_the_game_is_refused(void)
{
    static fixture test;
    const uint32_t too_many[] = {AREA_SIZE / RC3DS_MEMORY_COPY_SIZE + 1,
                                 UINT32_MAX / RC3DS_MEMORY_COPY_SIZE + 2};
    start(&test);

    for (size_t index = 0; index < sizeof too_many / sizeof too_many[0]; index++) {
        rc3ds_game_restart_request wanted = {
            .copies = HEAP, .copy_count = too_many[index], .constructors = HEAP};
        rc3ds_frame_header reply =
            exchange(&test, RC3DS_TYPE_GAME_RESTART, &RC3DS_GAME_RESTART_REQUEST_LAYOUT, &wanted);
        CHECK(error_code(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    }
    CHECK(test.game.starts == 0);
}

int main(void)
{
    RUN(the_info_tells_the_run_the_islands_and_the_loop);
    RUN(memory_reads_as_it_is_and_only_where_it_is);
    RUN(a_write_reaches_what_the_game_may_write);
    RUN(a_digest_is_the_crc32_of_the_range);
    RUN(memory_is_reserved_until_the_heap_has_no_room);
    RUN(a_patch_makes_every_copy);
    RUN(a_patch_that_cannot_be_made_is_refused_with_the_reason);
    RUN(a_game_resumes_only_after_a_crash_it_can_leave);
    RUN(a_restart_takes_its_lists_from_the_games_memory);
    RUN(a_restart_needs_no_lists);
    RUN(a_restart_with_a_list_outside_the_game_is_refused);
    return check_failures == 0 ? 0 : 1;
}
