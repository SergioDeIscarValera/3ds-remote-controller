#include "check.h"
#include "rc3ds/messages.h"
#include "rc3ds/probe.h"

#include <string.h>

enum { SINK_CAPACITY = 1024, REQUEST_CAPACITY = 64, SCREEN_BYTES = 10 };

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
} sink;

typedef struct {
    uint8_t pixels[SCREEN_BYTES];
    uint32_t result;
    int captures;
} fake_screens;

typedef struct {
    rc3ds_log log;
    fake_screens screens;
    rc3ds_probe probe;
    rc3ds_server server;
    sink written;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
} fixture;

static const rc3ds_screenshot_response SCREEN_LAYOUT = {
    .top_format = RC3DS_PIXEL_FORMAT_BGR8,
    .top_width = 2,
    .bottom_format = RC3DS_PIXEL_FORMAT_RGB565,
    .bottom_width = 1,
    .height = 1,
    .size = SCREEN_BYTES,
    .between_frames = 1,
};

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *written = context;
    if (written->size + size > sizeof written->bytes)
        return false;
    memcpy(written->bytes + written->size, data, size);
    written->size += size;
    return true;
}

static uint32_t capture_fake_screens(void *context, rc3ds_screenshot *out)
{
    fake_screens *screens = context;
    screens->captures++;
    if (screens->result != 0)
        return screens->result;
    out->layout = SCREEN_LAYOUT;
    out->pixels = screens->pixels;
    return 0;
}

static void start(fixture *test)
{
    memset(test, 0, sizeof *test);
    for (uint8_t index = 0; index < SCREEN_BYTES; index++)
        test->screens.pixels[index] = (uint8_t)(0xA0 + index);
    rc3ds_log_init(&test->log);
    rc3ds_probe_config probe = {
        .log = &test->log,
        .screens = {capture_fake_screens, &test->screens},
    };
    rc3ds_probe_init(&test->probe, &probe);
    rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE, .build = 1, .title_id = 0x000400000F3D5B00},
        .routes = test->probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = &test->written,
        .incoming = test->incoming,
        .outgoing = test->outgoing,
    };
    rc3ds_server_init(&test->server, &server);
}

/* Sends one request, then returns the reply's header; its payload follows in test->written. */
static rc3ds_frame_header exchange(fixture *test, uint16_t type, const rc3ds_layout *layout,
                                   const void *message)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + REQUEST_CAPACITY];
    size_t payload_length = 0;
    rc3ds_frame_header reply = {0};

    if (layout != NULL)
        rc3ds_message_encode(layout, message, frame + RC3DS_FRAME_HEADER_SIZE, REQUEST_CAPACITY,
                             &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = type,
        .request_id = 9,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    test->written.size = 0;
    rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + payload_length);
    rc3ds_frame_header_decode(test->written.bytes, &reply);
    return reply;
}

static bool decode_reply(const fixture *test, const rc3ds_frame_header *reply,
                         const rc3ds_layout *layout, void *message)
{
    return rc3ds_message_decode(layout, test->written.bytes + RC3DS_FRAME_HEADER_SIZE,
                                reply->payload_length, message) == RC3DS_MESSAGE_OK;
}

static uint16_t error_code_of(const fixture *test, const rc3ds_frame_header *reply)
{
    rc3ds_error_response error = {0};
    if (reply->type != RC3DS_TYPE_ERROR ||
        !decode_reply(test, reply, &RC3DS_ERROR_RESPONSE_LAYOUT, &error))
        return 0;
    return error.code;
}

static rc3ds_span read_screenshot(fixture *test, uint32_t offset, uint32_t length,
                                  rc3ds_frame_header *reply)
{
    rc3ds_screenshot_read_request request = {.offset = offset, .length = length};
    rc3ds_screenshot_read_response response = {0};

    *reply = exchange(test, RC3DS_TYPE_SCREENSHOT_READ, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT,
                      &request);
    if (reply->type == RC3DS_TYPE_SCREENSHOT_READ)
        decode_reply(test, reply, &RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, &response);
    return response.data;
}

static void a_stop_request_is_answered_and_raises_the_flag(void)
{
    static fixture test;
    start(&test);
    CHECK(!rc3ds_probe_stop_requested(&test.probe));

    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_PROBE_STOP, NULL, NULL);

    CHECK(reply.kind == RC3DS_FRAME_RESPONSE);
    CHECK(reply.type == RC3DS_TYPE_PROBE_STOP);
    CHECK(reply.request_id == 9);
    CHECK(reply.payload_length == 0);
    CHECK(rc3ds_probe_stop_requested(&test.probe));
}

static void a_malformed_stop_is_refused_and_changes_nothing(void)
{
    static fixture test;
    rc3ds_log_read_request extra = {.cursor = 0};
    start(&test);

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_PROBE_STOP, &RC3DS_LOG_READ_REQUEST_LAYOUT, &extra);

    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_MALFORMED_PAYLOAD);
    CHECK(!rc3ds_probe_stop_requested(&test.probe));
}

static void serves_the_log_from_a_cursor(void)
{
    static fixture test;
    rc3ds_log_read_request request = {.cursor = 6};
    rc3ds_log_read_response response = {0};
    start(&test);
    rc3ds_log_write(&test.log, (const uint8_t *)"hello world\n", 12);

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_LOG_READ, &RC3DS_LOG_READ_REQUEST_LAYOUT, &request);

    CHECK(reply.type == RC3DS_TYPE_LOG_READ);
    CHECK(decode_reply(&test, &reply, &RC3DS_LOG_READ_RESPONSE_LAYOUT, &response));
    CHECK(response.start == 6 && response.next == 12);
    CHECK(response.text.length == 6 && memcmp(response.text.data, "world\n", 6) == 0);
}

static void a_screenshot_describes_the_screens_and_serves_their_bytes(void)
{
    static fixture test;
    rc3ds_screenshot_response layout = {0};
    rc3ds_frame_header reply;
    start(&test);

    reply = exchange(&test, RC3DS_TYPE_SCREENSHOT, NULL, NULL);
    CHECK(reply.type == RC3DS_TYPE_SCREENSHOT);
    CHECK(decode_reply(&test, &reply, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &layout));
    CHECK(memcmp(&layout, &SCREEN_LAYOUT, sizeof layout) == 0);

    rc3ds_span bytes = read_screenshot(&test, 3, 4, &reply);
    CHECK(bytes.length == 4 && memcmp(bytes.data, test.screens.pixels + 3, 4) == 0);
    CHECK(test.screens.captures == 1);
}

static void a_read_stops_at_the_end_of_the_screenshot(void)
{
    static fixture test;
    rc3ds_frame_header reply;
    start(&test);
    exchange(&test, RC3DS_TYPE_SCREENSHOT, NULL, NULL);

    CHECK(read_screenshot(&test, 8, 100, &reply).length == 2);
    CHECK(reply.type == RC3DS_TYPE_SCREENSHOT_READ);
    CHECK(read_screenshot(&test, SCREEN_BYTES, 100, &reply).length == 0);
    CHECK(reply.type == RC3DS_TYPE_SCREENSHOT_READ);
    read_screenshot(&test, SCREEN_BYTES + 1, 1, &reply);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void nothing_is_served_before_a_screenshot_or_after_a_failed_one(void)
{
    static fixture test;
    rc3ds_frame_header reply;
    rc3ds_error_response error = {0};
    start(&test);

    read_screenshot(&test, 0, 1, &reply);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_STATE);

    exchange(&test, RC3DS_TYPE_SCREENSHOT, NULL, NULL);
    test.screens.result = 0xD8E007F7u;
    reply = exchange(&test, RC3DS_TYPE_SCREENSHOT, NULL, NULL);
    CHECK(decode_reply(&test, &reply, &RC3DS_ERROR_RESPONSE_LAYOUT, &error));
    CHECK(error.code == RC3DS_ERROR_CODE_OPERATION_FAILED && error.platform_result == 0xD8E007F7u);

    read_screenshot(&test, 0, 1, &reply);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_STATE);
}

int main(void)
{
    RUN(a_stop_request_is_answered_and_raises_the_flag);
    RUN(a_malformed_stop_is_refused_and_changes_nothing);
    RUN(serves_the_log_from_a_cursor);
    RUN(a_screenshot_describes_the_screens_and_serves_their_bytes);
    RUN(a_read_stops_at_the_end_of_the_screenshot);
    RUN(nothing_is_served_before_a_screenshot_or_after_a_failed_one);
    return check_failures == 0 ? 0 : 1;
}
