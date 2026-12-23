#include "check.h"
#include "rc3ds/profile.h"

#include <string.h>

enum { SINK_CAPACITY = 256, REQUEST_CAPACITY = 32, ROOM = 4096, MEMORY = 0x1000 };

static const uint8_t memory[512];

static struct {
    rc3ds_profile_result outcome;
    rc3ds_profile_order order;
    rc3ds_live live;
    rc3ds_profile profile;
    rc3ds_route routes[RC3DS_PROFILE_ROUTE_COUNT];
    rc3ds_server server;
    uint8_t written[SINK_CAPACITY];
    size_t written_size;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
} test;

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    (void)context;
    if (test.written_size + size > sizeof test.written)
        return false;
    memcpy(test.written + test.written_size, data, size);
    test.written_size += size;
    return true;
}

static const void *reach(void *context, uint32_t address, uint32_t size)
{
    (void)context;
    return address >= MEMORY && address - MEMORY + size <= sizeof memory
               ? memory + (address - MEMORY)
               : NULL;
}

static rc3ds_profile_result start_trace(void *context, const rc3ds_profile_order *order,
                                        rc3ds_profile_start_response *started)
{
    (void)context;
    test.order = *order;
    *started = (rc3ds_profile_start_response){.enter = 0x100, .events = 0x200, .capacity = 512};
    return test.outcome;
}

static rc3ds_profile_result stop_trace(void *context, rc3ds_profile_stop_response *stopped)
{
    (void)context;
    *stopped = (rc3ds_profile_stop_response){.count = 40, .lost = 2};
    return test.outcome;
}

static void start(rc3ds_profile_result outcome)
{
    memset(&test, 0, sizeof test);
    test.outcome = outcome;
    const rc3ds_live_port live = {.reach = reach};
    const rc3ds_profile_port port = {.start = start_trace, .stop = stop_trace};
    rc3ds_live_init(&test.live, &live);
    rc3ds_profile_init(&test.profile, &port, &test.live);
    rc3ds_profile_routes(&test.profile, test.routes);
    const rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE},
        .routes = test.routes,
        .route_count = RC3DS_PROFILE_ROUTE_COUNT,
        .write = write_to_sink,
        .incoming = test.incoming,
        .outgoing = test.outgoing,
    };
    rc3ds_server_init(&test.server, &server);
}

/* Sends one request and decodes the reply. Returns the code of an error, or 0. */
static uint16_t exchange(uint16_t type, const rc3ds_layout *layout, const void *message,
                         const rc3ds_layout *response_layout, void *response)
{
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE + REQUEST_CAPACITY];
    size_t length = 0;
    rc3ds_frame_header reply = {0};
    rc3ds_error_response error = {0};
    rc3ds_message_encode(layout, message, bytes + RC3DS_FRAME_HEADER_SIZE, REQUEST_CAPACITY,
                         &length);
    const rc3ds_frame_header header = {.kind = RC3DS_FRAME_REQUEST,
                                       .type = type,
                                       .request_id = 3,
                                       .payload_length = (uint32_t)length};
    rc3ds_frame_header_encode(&header, bytes);
    test.written_size = 0;
    rc3ds_server_feed(&test.server, bytes, RC3DS_FRAME_HEADER_SIZE + length);
    rc3ds_frame_header_decode(test.written, &reply);
    const uint8_t *payload = test.written + RC3DS_FRAME_HEADER_SIZE;
    if (reply.type == RC3DS_TYPE_ERROR) {
        rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, payload, reply.payload_length, &error);
        return error.code;
    }
    CHECK(rc3ds_message_decode(response_layout, payload, reply.payload_length, response) ==
          RC3DS_MESSAGE_OK);
    return 0;
}

static uint16_t ask_to_watch(uint32_t address, uint32_t size, rc3ds_profile_start_response *started)
{
    const rc3ds_profile_start_request request = {
        .room = ROOM, .watch_address = address, .watch_size = size};
    return exchange(RC3DS_TYPE_PROFILE_START, &RC3DS_PROFILE_START_REQUEST_LAYOUT, &request,
                    &RC3DS_PROFILE_START_RESPONSE_LAYOUT, started);
}

static uint16_t ask_to_start(rc3ds_profile_start_response *started)
{
    return ask_to_watch(0, 0, started);
}

static uint16_t ask_to_stop(rc3ds_profile_stop_response *stopped)
{
    return exchange(RC3DS_TYPE_PROFILE_STOP, &RC3DS_PROFILE_STOP_REQUEST_LAYOUT, NULL,
                    &RC3DS_PROFILE_STOP_RESPONSE_LAYOUT, stopped);
}

static void tells_where_the_trace_is_and_how_much_it_holds(void)
{
    rc3ds_profile_start_response started = {0};
    rc3ds_profile_stop_response stopped = {0};
    start(RC3DS_PROFILE_DONE);

    CHECK(ask_to_start(&started) == 0 && test.order.room == ROOM);
    CHECK(test.order.watched_size == 0);
    CHECK(started.enter == 0x100 && started.events == 0x200 && started.capacity == 512);
    CHECK(ask_to_stop(&stopped) == 0 && stopped.count == 40 && stopped.lost == 2);
}

static void watches_what_lies_in_the_games_memory(void)
{
    rc3ds_profile_start_response started = {0};
    start(RC3DS_PROFILE_DONE);

    CHECK(ask_to_watch(MEMORY + 8, 256, &started) == 0);
    CHECK(test.order.watched == memory + 8 && test.order.watched_size == 256);
    CHECK(ask_to_watch(MEMORY, 257, &started) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_watch(0x10, 4, &started) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void says_why_it_cannot(void)
{
    rc3ds_profile_start_response started = {0};
    rc3ds_profile_stop_response stopped = {0};

    start(RC3DS_PROFILE_NO_ROOM);
    CHECK(ask_to_start(&started) == RC3DS_ERROR_CODE_OPERATION_FAILED);
    start(RC3DS_PROFILE_NO_FRAME);
    CHECK(ask_to_stop(&stopped) == RC3DS_ERROR_CODE_OPERATION_FAILED);
}

int main(void)
{
    RUN(tells_where_the_trace_is_and_how_much_it_holds);
    RUN(watches_what_lies_in_the_games_memory);
    RUN(says_why_it_cannot);
    return check_failures == 0 ? 0 : 1;
}
