#include "check.h"
#include "rc3ds/recorder.h"
#include "rc3ds/recording.h"

#include <string.h>

enum { SINK_CAPACITY = 0x400, REQUEST_CAPACITY = 128, LIST = 0x08000000, LIST_SIZE = 16 };

typedef struct {
    rc3ds_recording_result outcome;
    rc3ds_recording_order order;
    rc3ds_replay replay;
    int stops;
    int keeps;
} fake_recorder;

typedef struct {
    uint8_t list[LIST_SIZE];
    fake_recorder recorder;
    rc3ds_live live;
    rc3ds_recording recording;
    rc3ds_route routes[RC3DS_RECORDING_ROUTE_COUNT];
    rc3ds_server server;
    uint8_t written[SINK_CAPACITY];
    size_t written_size;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
} fixture;

static fixture test;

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
    return address >= LIST && address - LIST <= LIST_SIZE && size <= LIST_SIZE - (address - LIST)
               ? test.list + (address - LIST)
               : NULL;
}

static rc3ds_recording_result start_recorder(void *context, const rc3ds_recording_order *order,
                                             uint32_t *room)
{
    fake_recorder *recorder = context;
    recorder->order = *order;
    *room = order->room / 2;
    return recorder->outcome;
}

static rc3ds_recording_result stop_recorder(void *context)
{
    fake_recorder *recorder = context;
    recorder->stops++;
    return recorder->outcome;
}

static rc3ds_recording_result keep_moment(void *context)
{
    fake_recorder *recorder = context;
    recorder->keeps++;
    return recorder->outcome;
}

static rc3ds_recording_result go(void *context, const rc3ds_replay *wanted, uint32_t *moment)
{
    fake_recorder *recorder = context;
    recorder->replay = *wanted;
    *moment = wanted->frame - 1;
    return recorder->outcome;
}

static rc3ds_recording_status_response status(void *context)
{
    (void)context;
    return (rc3ds_recording_status_response){
        .mode = RC3DS_RECORDER_MODE_REPLAYS, .first = 1, .last = 99, .room = 7};
}

static void start(void)
{
    memset(&test, 0, sizeof test);
    const rc3ds_live_port memory = {.reach = reach};
    const rc3ds_recording_port port = {.context = &test.recorder,
                                       .start = start_recorder,
                                       .stop = stop_recorder,
                                       .keep = keep_moment,
                                       .go = go,
                                       .status = status};
    rc3ds_live_init(&test.live, &memory);
    rc3ds_recording_init(&test.recording, &port, &test.live);
    rc3ds_recording_routes(&test.recording, test.routes);
    const rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE},
        .routes = test.routes,
        .route_count = RC3DS_RECORDING_ROUTE_COUNT,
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

static uint16_t ask_to_start(const rc3ds_recording_start_request *wanted, uint32_t *room)
{
    rc3ds_recording_start_response response = {0};
    uint16_t error = exchange(RC3DS_TYPE_RECORDING_START, &RC3DS_RECORDING_START_REQUEST_LAYOUT,
                              wanted, &RC3DS_RECORDING_START_RESPONSE_LAYOUT, &response);
    *room = response.room;
    return error;
}

static uint16_t ask_to_go(const rc3ds_recording_go_request *wanted, uint32_t *moment)
{
    rc3ds_recording_go_response response = {0};
    uint16_t error = exchange(RC3DS_TYPE_RECORDING_GO, &RC3DS_RECORDING_GO_REQUEST_LAYOUT, wanted,
                              &RC3DS_RECORDING_GO_RESPONSE_LAYOUT, &response);
    *moment = response.moment;
    return error;
}

static void starts_with_the_exceptions_left_in_memory(void)
{
    uint32_t room;
    start();
    test.list[0] = 0x10;
    test.list[4] = 0x20;
    test.list[8] = 0x30;

    CHECK(ask_to_start(&(rc3ds_recording_start_request){LIST, 2, 30, 4096}, &room) == 0);

    const rc3ds_recording_order *order = &test.recorder.order;
    CHECK(room == 2048 && order->interval == 30 && order->room == 4096 && order->except_count == 2);
    CHECK(rc3ds_recording_range_at(order->except, 0).address == 0x10);
    CHECK(rc3ds_recording_range_at(order->except, 0).size == 0x20);
    CHECK(rc3ds_recording_range_at(order->except, 1).address == 0x30);
}

static void refuses_a_start_that_makes_no_sense(void)
{
    uint32_t room;
    start();

    CHECK(ask_to_start(&(rc3ds_recording_start_request){LIST, 3, 30, 4096}, &room) ==
          RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(ask_to_start(&(rc3ds_recording_start_request){LIST, 1, 0, 4096}, &room) ==
          RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(test.recorder.order.interval == 0);
}

static void goes_to_a_frame_or_loops_over_some(void)
{
    uint32_t moment;
    start();

    const rc3ds_replay *replay = &test.recorder.replay;
    CHECK(ask_to_go(&(rc3ds_recording_go_request){.frame = 10}, &moment) == 0 && moment == 9);
    CHECK(replay->frame == 10 && replay->until == RC3DS_RECORDER_NOWHERE);
    CHECK(replay->watched_size == 0);
    CHECK(ask_to_go(&(rc3ds_recording_go_request){.frame = 10, .until = 25}, &moment) == 0);
    CHECK(replay->until == 25);
    CHECK(ask_to_go(&(rc3ds_recording_go_request){.frame = 10, .until = 10}, &moment) ==
          RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void watches_what_lies_in_the_games_memory(void)
{
    uint32_t moment;
    rc3ds_recording_go_request wanted = {.frame = 10, .watch_address = LIST + 4, .watch_size = 8};
    start();

    CHECK(ask_to_go(&wanted, &moment) == 0);

    CHECK(test.recorder.replay.watched == test.list + 4);
    CHECK(test.recorder.replay.watched_size == 8);
    wanted.watch_size = LIST_SIZE;
    CHECK(ask_to_go(&wanted, &moment) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void keeps_the_moment_that_the_game_is_in(void)
{
    start();
    CHECK(exchange(RC3DS_TYPE_RECORDING_KEEP, &RC3DS_RECORDING_KEEP_REQUEST_LAYOUT, NULL,
                   &RC3DS_RECORDING_KEEP_RESPONSE_LAYOUT, NULL) == 0);
    CHECK(test.recorder.keeps == 1);
    test.recorder.outcome = RC3DS_RECORDING_NOT_THERE;
    CHECK(exchange(RC3DS_TYPE_RECORDING_KEEP, &RC3DS_RECORDING_KEEP_REQUEST_LAYOUT, NULL,
                   &RC3DS_RECORDING_KEEP_RESPONSE_LAYOUT, NULL) == RC3DS_ERROR_CODE_INVALID_STATE);
}

static void tells_the_status_and_stops(void)
{
    rc3ds_recording_status_response now = {0};
    start();

    CHECK(exchange(RC3DS_TYPE_RECORDING_STATUS, &RC3DS_RECORDING_STATUS_REQUEST_LAYOUT, NULL,
                   &RC3DS_RECORDING_STATUS_RESPONSE_LAYOUT, &now) == 0);
    CHECK(now.mode == RC3DS_RECORDER_MODE_REPLAYS && now.first == 1 && now.last == 99);
    CHECK(exchange(RC3DS_TYPE_RECORDING_STOP, &RC3DS_RECORDING_STOP_REQUEST_LAYOUT, NULL,
                   &RC3DS_RECORDING_STOP_RESPONSE_LAYOUT, NULL) == 0);
    CHECK(test.recorder.stops == 1);
}

static void tells_why_it_cannot(void)
{
    static const struct {
        rc3ds_recording_result outcome;
        uint16_t code;
    } cases[] = {
        {RC3DS_RECORDING_NO_ROOM, RC3DS_ERROR_CODE_OPERATION_FAILED},
        {RC3DS_RECORDING_NO_FRAME, RC3DS_ERROR_CODE_OPERATION_FAILED},
        {RC3DS_RECORDING_NOT_THERE, RC3DS_ERROR_CODE_INVALID_STATE},
        {RC3DS_RECORDING_CANNOT_LEAVE, RC3DS_ERROR_CODE_INVALID_STATE},
    };
    uint32_t moment;
    for (size_t index = 0; index < sizeof cases / sizeof cases[0]; index++) {
        start();
        test.recorder.outcome = cases[index].outcome;
        CHECK(ask_to_go(&(rc3ds_recording_go_request){.frame = 1}, &moment) == cases[index].code);
    }
}

int main(void)
{
    RUN(starts_with_the_exceptions_left_in_memory);
    RUN(refuses_a_start_that_makes_no_sense);
    RUN(goes_to_a_frame_or_loops_over_some);
    RUN(watches_what_lies_in_the_games_memory);
    RUN(keeps_the_moment_that_the_game_is_in);
    RUN(tells_the_status_and_stops);
    RUN(tells_why_it_cannot);
    return check_failures != 0;
}
