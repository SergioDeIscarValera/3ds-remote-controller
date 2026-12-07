#include "check.h"
#include "rc3ds/messages.h"
#include "rc3ds/probe.h"

#include <string.h>

enum { SINK_CAPACITY = 1024 };

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
} sink;

typedef struct {
    rc3ds_log log;
    rc3ds_probe probe;
    rc3ds_server server;
    sink written;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
} fixture;

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *written = context;
    if (written->size + size > sizeof written->bytes)
        return false;
    memcpy(written->bytes + written->size, data, size);
    written->size += size;
    return true;
}

static void start(fixture *test)
{
    memset(&test->written, 0, sizeof test->written);
    rc3ds_log_init(&test->log);
    rc3ds_probe_init(&test->probe, &test->log);
    rc3ds_server_config config = {
        .identity = {.role = RC3DS_ROLE_PROBE, .build = 1, .title_id = 0x000400000F3D5B00},
        .routes = test->probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = &test->written,
        .incoming = test->incoming,
        .outgoing = test->outgoing,
    };
    rc3ds_server_init(&test->server, &config);
}

static rc3ds_frame_header send_stop(fixture *test, uint32_t extra_bytes)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 4] = {0};
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = RC3DS_TYPE_PROBE_STOP,
        .request_id = 9,
        .payload_length = extra_bytes,
    };
    rc3ds_frame_header reply = {0};

    rc3ds_frame_header_encode(&header, frame);
    rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + extra_bytes);
    rc3ds_frame_header_decode(test->written.bytes, &reply);
    return reply;
}

static void a_stop_request_is_answered_and_raises_the_flag(void)
{
    static fixture test;
    start(&test);
    CHECK(!rc3ds_probe_stop_requested(&test.probe));

    rc3ds_frame_header reply = send_stop(&test, 0);

    CHECK(reply.kind == RC3DS_FRAME_RESPONSE);
    CHECK(reply.type == RC3DS_TYPE_PROBE_STOP);
    CHECK(reply.request_id == 9);
    CHECK(reply.payload_length == 0);
    CHECK(rc3ds_probe_stop_requested(&test.probe));
}

static void a_malformed_stop_is_refused_and_changes_nothing(void)
{
    static fixture test;
    start(&test);

    rc3ds_frame_header reply = send_stop(&test, 4);

    CHECK(reply.type == RC3DS_TYPE_ERROR);
    CHECK(!rc3ds_probe_stop_requested(&test.probe));
}

static void serves_the_log_from_a_cursor(void)
{
    static fixture test;
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 8];
    size_t payload_length = 0;
    rc3ds_log_read_request request = {.cursor = 6};
    rc3ds_frame_header reply = {0};
    rc3ds_log_read_response response = {0};
    start(&test);
    rc3ds_log_write(&test.log, (const uint8_t *)"hello world\n", 12);

    rc3ds_message_encode(&RC3DS_LOG_READ_REQUEST_LAYOUT, &request, frame + RC3DS_FRAME_HEADER_SIZE,
                         8, &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = RC3DS_TYPE_LOG_READ,
        .request_id = 3,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    rc3ds_server_feed(&test.server, frame, RC3DS_FRAME_HEADER_SIZE + payload_length);

    rc3ds_frame_header_decode(test.written.bytes, &reply);
    CHECK(reply.type == RC3DS_TYPE_LOG_READ);
    CHECK(rc3ds_message_decode(&RC3DS_LOG_READ_RESPONSE_LAYOUT,
                               test.written.bytes + RC3DS_FRAME_HEADER_SIZE, reply.payload_length,
                               &response) == RC3DS_MESSAGE_OK);
    CHECK(response.start == 6 && response.next == 12);
    CHECK(response.text.length == 6 && memcmp(response.text.data, "world\n", 6) == 0);
}

int main(void)
{
    RUN(a_stop_request_is_answered_and_raises_the_flag);
    RUN(a_malformed_stop_is_refused_and_changes_nothing);
    RUN(serves_the_log_from_a_cursor);
    return check_failures == 0 ? 0 : 1;
}
