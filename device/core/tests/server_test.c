#include "check.h"
#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <string.h>

enum { SINK_CAPACITY = 1024, CUSTOM_TYPE = 100 };

static const uint32_t PLATFORM_RESULT = 0xC8E083FC;

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
    size_t read_position;
    bool refuse_writes;
} sink;

typedef struct {
    rc3ds_frame_header header;
    const uint8_t *payload;
} response;

typedef struct {
    int held;
    int takes;
    bool written_unheld;
} answering;

typedef struct {
    rc3ds_server server;
    sink written;
    answering lock;
    int custom_calls;
} fixture;

static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_AGENT,
    .build = 7,
    .title_id = 0x000400000F3D5000,
    .features = 3,
    .console_id = {(const uint8_t *)"0123456789abcdef", 16},
};

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *out = context;
    if (out->refuse_writes || out->size + size > SINK_CAPACITY)
        return false;
    memcpy(out->bytes + out->size, data, size);
    out->size += size;
    return true;
}

static void handle_custom(void *context, const rc3ds_request *request)
{
    int *calls = context;
    rc3ds_ping_response reply = {.token = (uint32_t)request->length};
    (*calls)++;
    if (request->length == 0)
        rc3ds_request_fail_platform(request, PLATFORM_RESULT, "platform refused");
    else
        rc3ds_request_reply(request, &RC3DS_PING_RESPONSE_LAYOUT, &reply);
}

static void start(fixture *test)
{
    static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
    static rc3ds_route routes[1];

    memset(test, 0, sizeof *test);
    routes[0] = (rc3ds_route){CUSTOM_TYPE, handle_custom, &test->custom_calls};
    rc3ds_server_config config = {
        .identity = IDENTITY,
        .routes = routes,
        .route_count = 1,
        .write = write_to_sink,
        .write_context = &test->written,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&test->server, &config);
}

static bool feed_frame(fixture *test, rc3ds_frame_kind kind, uint16_t type, uint32_t request_id,
                       const uint8_t *payload, uint32_t length)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 64];
    rc3ds_frame_header header = {
        .kind = kind,
        .type = type,
        .request_id = request_id,
        .payload_length = length,
    };
    rc3ds_frame_header_encode(&header, frame);
    if (length > 0)
        memcpy(frame + RC3DS_FRAME_HEADER_SIZE, payload, length);
    return rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + length);
}

static bool next_response(fixture *test, response *out)
{
    sink *written = &test->written;
    if (written->size - written->read_position < RC3DS_FRAME_HEADER_SIZE)
        return false;
    if (rc3ds_frame_header_decode(written->bytes + written->read_position, &out->header) !=
        RC3DS_FRAME_OK)
        return false;
    out->payload = written->bytes + written->read_position + RC3DS_FRAME_HEADER_SIZE;
    written->read_position += RC3DS_FRAME_HEADER_SIZE + out->header.payload_length;
    return written->read_position <= written->size;
}

static void check_error_with_result(fixture *test, uint32_t request_id, uint16_t code,
                                    uint32_t platform_result)
{
    response reply;
    rc3ds_error_response error = {0};

    CHECK(next_response(test, &reply));
    CHECK(reply.header.kind == RC3DS_FRAME_RESPONSE);
    CHECK(reply.header.type == RC3DS_TYPE_ERROR);
    CHECK(reply.header.request_id == request_id);
    CHECK(rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &error) == RC3DS_MESSAGE_OK);
    CHECK(error.code == code);
    CHECK(error.platform_result == platform_result);
    CHECK(error.detail.length > 0);
}

static void check_error(fixture *test, uint32_t request_id, uint16_t code)
{
    check_error_with_result(test, request_id, code, 0);
}

static void hello_reports_the_identity(void)
{
    const uint8_t payload[] = {0x04, 0x00, 't', 'e', 's', 't'};
    fixture test;
    response reply;
    rc3ds_hello_response hello = {0};
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_HELLO, 11, payload, sizeof payload));

    CHECK(next_response(&test, &reply));
    CHECK(reply.header.kind == RC3DS_FRAME_RESPONSE);
    CHECK(reply.header.type == RC3DS_TYPE_HELLO);
    CHECK(reply.header.request_id == 11);
    CHECK(rc3ds_message_decode(&RC3DS_HELLO_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &hello) == RC3DS_MESSAGE_OK);
    CHECK(hello.role == IDENTITY.role);
    CHECK(hello.build == IDENTITY.build);
    CHECK(hello.title_id == IDENTITY.title_id);
    CHECK(hello.features == IDENTITY.features);
    CHECK(hello.console_id.length == 16);
    CHECK(memcmp(hello.console_id.data, "0123456789abcdef", 16) == 0);
}

static void ping_echoes_the_token(void)
{
    const uint8_t payload[] = {0x78, 0x56, 0x34, 0x12};
    fixture test;
    response reply;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 5, payload, sizeof payload));

    CHECK(next_response(&test, &reply));
    CHECK(reply.header.type == RC3DS_TYPE_PING);
    CHECK(reply.header.request_id == 5);
    CHECK(reply.header.payload_length == sizeof payload);
    CHECK(memcmp(reply.payload, payload, sizeof payload) == 0);
}

static void answers_several_requests_in_order(void)
{
    const uint8_t first[] = {1, 0, 0, 0};
    const uint8_t second[] = {2, 0, 0, 0};
    fixture test;
    response reply;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 1, first, sizeof first));
    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 2, second, sizeof second));

    CHECK(next_response(&test, &reply) && reply.header.request_id == 1 && reply.payload[0] == 1);
    CHECK(next_response(&test, &reply) && reply.header.request_id == 2 && reply.payload[0] == 2);
    CHECK(!next_response(&test, &reply));
}

static void routes_receive_their_requests(void)
{
    const uint8_t payload[] = {9, 9, 9};
    fixture test;
    response reply;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, CUSTOM_TYPE, 21, payload, sizeof payload));

    CHECK(test.custom_calls == 1);
    CHECK(next_response(&test, &reply));
    CHECK(reply.header.type == CUSTOM_TYPE);
    CHECK(reply.header.request_id == 21);
    CHECK(reply.payload[0] == sizeof payload);
}

static void a_platform_failure_carries_the_platform_result(void)
{
    fixture test;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, CUSTOM_TYPE, 22, NULL, 0));

    check_error_with_result(&test, 22, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_RESULT);
}

static void an_unknown_type_gets_an_error_and_the_connection_stays_open(void)
{
    fixture test;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, 999, 31, NULL, 0));

    check_error(&test, 31, RC3DS_ERROR_CODE_UNKNOWN_TYPE);
    CHECK(test.custom_calls == 0);
}

static void a_payload_that_does_not_decode_gets_an_error(void)
{
    const uint8_t short_token[] = {1, 2, 3};
    fixture test;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 41, short_token, 3));

    check_error(&test, 41, RC3DS_ERROR_CODE_MALFORMED_PAYLOAD);
}

static void a_frame_that_is_not_a_request_gets_an_error(void)
{
    const uint8_t payload[] = {1, 0, 0, 0};
    fixture test;
    start(&test);

    CHECK(feed_frame(&test, RC3DS_FRAME_RESPONSE, RC3DS_TYPE_PING, 51, payload, sizeof payload));
    CHECK(feed_frame(&test, RC3DS_FRAME_EVENT, RC3DS_TYPE_PING, 52, payload, sizeof payload));

    check_error(&test, 51, RC3DS_ERROR_CODE_NOT_A_REQUEST);
    check_error(&test, 52, RC3DS_ERROR_CODE_NOT_A_REQUEST);
}

static void a_version_mismatch_is_reported_before_closing(void)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE] = {'R', 'C', '3', 'D', RC3DS_PROTOCOL_VERSION + 1};
    const uint8_t payload[] = {1, 0, 0, 0};
    fixture test;
    response reply;
    start(&test);

    CHECK(!rc3ds_server_feed(&test.server, frame, sizeof frame));

    check_error(&test, 0, RC3DS_ERROR_CODE_UNSUPPORTED_VERSION);
    CHECK(!feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 1, payload, sizeof payload));
    CHECK(!next_response(&test, &reply));
}

static void garbage_closes_the_connection_without_a_reply(void)
{
    const uint8_t garbage[RC3DS_FRAME_HEADER_SIZE] = "GET / HTTP/1.1\r";
    fixture test;
    start(&test);

    CHECK(!rc3ds_server_feed(&test.server, garbage, sizeof garbage));

    CHECK(test.written.size == 0);
}

static void a_failed_write_closes_the_connection(void)
{
    const uint8_t payload[] = {1, 0, 0, 0};
    fixture test;
    start(&test);
    test.written.refuse_writes = true;

    CHECK(!feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 1, payload, sizeof payload));
    CHECK(!feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 2, payload, sizeof payload));
}

static void hold(void *context)
{
    answering *lock = context;
    lock->held++;
    lock->takes++;
}

static void let_go(void *context)
{
    ((answering *)context)->held--;
}

static bool write_while_held(void *context, const uint8_t *data, size_t size)
{
    fixture *test = context;
    test->lock.written_unheld |= test->lock.held != 1;
    return write_to_sink(&test->written, data, size);
}

static void every_answer_is_written_under_the_lock(void)
{
    const uint8_t payload[] = {1, 0, 0, 0};
    fixture test;
    start(&test);
    test.server.config.answering = (rc3ds_lock){hold, let_go, &test.lock};
    test.server.config.write = write_while_held;
    test.server.config.write_context = &test;

    feed_frame(&test, RC3DS_FRAME_REQUEST, RC3DS_TYPE_PING, 1, payload, sizeof payload);
    feed_frame(&test, RC3DS_FRAME_REQUEST, CUSTOM_TYPE, 2, NULL, 0);

    CHECK(test.lock.takes == 2 && test.lock.held == 0 && !test.lock.written_unheld);
}

int main(void)
{
    RUN(hello_reports_the_identity);
    RUN(ping_echoes_the_token);
    RUN(answers_several_requests_in_order);
    RUN(routes_receive_their_requests);
    RUN(a_platform_failure_carries_the_platform_result);
    RUN(an_unknown_type_gets_an_error_and_the_connection_stays_open);
    RUN(a_payload_that_does_not_decode_gets_an_error);
    RUN(a_frame_that_is_not_a_request_gets_an_error);
    RUN(a_version_mismatch_is_reported_before_closing);
    RUN(garbage_closes_the_connection_without_a_reply);
    RUN(a_failed_write_closes_the_connection);
    RUN(every_answer_is_written_under_the_lock);
    return check_failures == 0 ? 0 : 1;
}
