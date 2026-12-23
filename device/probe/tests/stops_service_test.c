#include "check.h"
#include "rc3ds/stops.h"

#include <string.h>

enum { SINK_CAPACITY = 256, REQUEST_CAPACITY = 32, MEMORY = 0x1000, WAIT = 30 };

static uint8_t memory[1024];

static struct {
    rc3ds_stops_result outcome;
    rc3ds_stops_order order;
    uint32_t waited_ms;
    rc3ds_live live;
    rc3ds_stops_service stops;
    rc3ds_route routes[RC3DS_STOPS_ROUTE_COUNT];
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

static rc3ds_stops_result set(void *context, const rc3ds_stops_order *order,
                              rc3ds_stops_set_response *response)
{
    (void)context;
    test.order = *order;
    *response = (rc3ds_stops_set_response){.here = 0x100, .registers = 0x200};
    return test.outcome;
}

static rc3ds_stops_status_response status(void *context, uint32_t wait_ms)
{
    (void)context;
    test.waited_ms = wait_ms;
    return (rc3ds_stops_status_response){.stopped = 1, .place = 3, .frame = 40, .passes = 2};
}

static rc3ds_stops_result go_on(void *context)
{
    (void)context;
    return test.outcome;
}

static void start(rc3ds_stops_result outcome)
{
    memset(&test, 0, sizeof test);
    test.outcome = outcome;
    const rc3ds_live_port live = {.reach = reach};
    const rc3ds_stops_port port = {.set = set, .status = status, .go_on = go_on};
    rc3ds_live_init(&test.live, &live);
    rc3ds_stops_init(&test.stops, &port, &test.live);
    rc3ds_stops_routes(&test.stops, test.routes);
    const rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE},
        .routes = test.routes,
        .route_count = RC3DS_STOPS_ROUTE_COUNT,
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

static uint16_t ask_to_set(const rc3ds_stops_set_request *request,
                           rc3ds_stops_set_response *response)
{
    return exchange(RC3DS_TYPE_STOPS_SET, &RC3DS_STOPS_SET_REQUEST_LAYOUT, request,
                    &RC3DS_STOPS_SET_RESPONSE_LAYOUT, response);
}

static uint16_t ask_for_status(uint32_t wait_ms, rc3ds_stops_status_response *response)
{
    const rc3ds_stops_status_request request = {.wait_ms = wait_ms};
    return exchange(RC3DS_TYPE_STOPS_STATUS, &RC3DS_STOPS_STATUS_REQUEST_LAYOUT, &request,
                    &RC3DS_STOPS_STATUS_RESPONSE_LAYOUT, response);
}

static uint16_t ask_to_go_on(void)
{
    return exchange(RC3DS_TYPE_STOPS_GO_ON, &RC3DS_STOPS_GO_ON_REQUEST_LAYOUT, NULL,
                    &RC3DS_STOPS_GO_ON_RESPONSE_LAYOUT, NULL);
}

static void takes_an_order_and_tells_what_to_call(void)
{
    rc3ds_stops_set_response response = {0};
    start(RC3DS_STOPS_DONE);

    CHECK(ask_to_set(&(rc3ds_stops_set_request){.path = MEMORY + 8, .legs = 2, .wanted = 5},
                     &response) == 0);
    CHECK(test.order.path == memory + 8 && test.order.legs == 2 && test.order.wanted == 5);
    CHECK(!test.order.stops_at_wanted);
    CHECK(response.here == 0x100 && response.registers == 0x200);
}

static void refuses_a_path_outside_the_games_memory_and_too_many_places(void)
{
    rc3ds_stops_set_response response = {0};
    start(RC3DS_STOPS_DONE);

    CHECK(ask_to_set(&(rc3ds_stops_set_request){.path = MEMORY + 1020, .legs = 2}, &response) ==
          RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_set(&(rc3ds_stops_set_request){.wanted = RC3DS_STOPS_MOST + 1}, &response) ==
          RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_set(&(rc3ds_stops_set_request){.wanted = RC3DS_STOPS_MOST}, &response) == 0);
}

static uint16_t ask_to_watch(uint32_t address, uint32_t size, uint32_t count)
{
    rc3ds_stops_set_response response = {0};
    size_t written;
    for (uint32_t index = 0; index < RC3DS_STOPS_MOST_RANGES; index++)
        rc3ds_message_encode(&RC3DS_ADDRESS_RANGE_LAYOUT, &(rc3ds_address_range){address, size},
                             memory + index * RC3DS_ADDRESS_RANGE_SIZE, RC3DS_ADDRESS_RANGE_SIZE,
                             &written);
    return ask_to_set(&(rc3ds_stops_set_request){.watched = MEMORY, .watched_count = count},
                      &response);
}

static void watches_ranges_that_lie_in_the_games_memory(void)
{
    start(RC3DS_STOPS_DONE);

    CHECK(ask_to_watch(MEMORY + 256, 32, RC3DS_STOPS_MOST_RANGES) == 0);
    CHECK(test.order.range_count == RC3DS_STOPS_MOST_RANGES);
    CHECK(test.order.ranges[7].start == memory + 256 && test.order.ranges[7].size == 32);
    CHECK(ask_to_watch(MEMORY + 256, 33, 8) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_watch(MEMORY + 256, 4, 9) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_watch(MEMORY + 1022, 4, 1) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void tells_where_the_game_is_stopped_after_a_wait_that_has_a_limit(void)
{
    rc3ds_stops_status_response response = {0};
    start(RC3DS_STOPS_DONE);

    CHECK(ask_for_status(WAIT, &response) == 0 && test.waited_ms == WAIT);
    CHECK(response.stopped == 1 && response.place == 3);
    CHECK(response.frame == 40 && response.passes == 2);
    CHECK(ask_for_status(60000, &response) == 0 && test.waited_ms == RC3DS_STOPS_MOST_WAIT_MS);
}

static void refuses_what_the_game_is_not_ready_for(void)
{
    static const rc3ds_stops_result reasons[] = {RC3DS_STOPS_BUSY, RC3DS_STOPS_NOT_STOPPED,
                                                 RC3DS_STOPS_NO_CODE};
    rc3ds_stops_set_response response = {0};
    for (size_t index = 0; index < sizeof reasons / sizeof *reasons; index++) {
        start(reasons[index]);
        CHECK(ask_to_set(&(rc3ds_stops_set_request){0}, &response) ==
              RC3DS_ERROR_CODE_INVALID_STATE);
        CHECK(ask_to_go_on() == RC3DS_ERROR_CODE_INVALID_STATE);
    }
}

static void lets_a_stopped_game_go_on(void)
{
    start(RC3DS_STOPS_DONE);
    CHECK(ask_to_go_on() == 0);
}

int main(void)
{
    RUN(takes_an_order_and_tells_what_to_call);
    RUN(refuses_a_path_outside_the_games_memory_and_too_many_places);
    RUN(watches_ranges_that_lie_in_the_games_memory);
    RUN(tells_where_the_game_is_stopped_after_a_wait_that_has_a_limit);
    RUN(refuses_what_the_game_is_not_ready_for);
    RUN(lets_a_stopped_game_go_on);
    return check_failures != 0;
}
