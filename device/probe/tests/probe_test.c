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
    rc3ds_probe_init(&test->probe);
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

int main(void)
{
    RUN(a_stop_request_is_answered_and_raises_the_flag);
    RUN(a_malformed_stop_is_refused_and_changes_nothing);
    return check_failures == 0 ? 0 : 1;
}
