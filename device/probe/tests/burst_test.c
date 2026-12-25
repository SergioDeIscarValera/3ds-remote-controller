#include "check.h"
#include "rc3ds/burst.h"

#include <stdlib.h>
#include <string.h>

enum { WIDTH = 8, HEIGHT = 4, PICTURE_SIZE = WIDTH * HEIGHT * 3, REQUEST_CAPACITY = 32 };

static const rc3ds_burst_request THREE = {.pictures = 3, .quiet_ms = 2};

static rc3ds_burst_plan plan_of(const rc3ds_burst_request *order, uint32_t heard, uint64_t now_us)
{
    static rc3ds_burst_plan plan;
    rc3ds_burst_plan_begin(&plan, order, heard, now_us);
    return plan;
}

static void waits_for_the_quiet(void)
{
    rc3ds_burst_plan plan = plan_of(&THREE, 7, 1000);

    CHECK(!rc3ds_burst_plan_wants(&plan, 7, 2999));
    CHECK(!plan.began);
    CHECK(rc3ds_burst_plan_wants(&plan, 7, 3000));
    CHECK(plan.began);
}

static void starts_the_quiet_over_when_something_comes(void)
{
    rc3ds_burst_plan plan = plan_of(&THREE, 7, 1000);

    CHECK(!rc3ds_burst_plan_wants(&plan, 8, 2500));
    CHECK(!rc3ds_burst_plan_wants(&plan, 8, 4499));
    CHECK(rc3ds_burst_plan_wants(&plan, 8, 4500));
}

static void goes_on_once_it_began_whatever_comes(void)
{
    rc3ds_burst_plan plan = plan_of(&THREE, 0, 0);

    CHECK(rc3ds_burst_plan_wants(&plan, 0, 2000));
    CHECK(rc3ds_burst_plan_wants(&plan, 9, 2001));
}

static void keeps_as_many_as_asked_and_counts_from_the_first(void)
{
    rc3ds_burst_plan plan = plan_of(&(rc3ds_burst_request){.pictures = 2}, 0, 0);

    CHECK(rc3ds_burst_plan_wants(&plan, 0, 5000));
    rc3ds_burst_plan_keep(&plan, 40, 5000);
    CHECK(!rc3ds_burst_plan_done(&plan));
    rc3ds_burst_plan_keep(&plan, 42, 38000);
    CHECK(rc3ds_burst_plan_done(&plan));
    CHECK(!rc3ds_burst_plan_wants(&plan, 0, 50000));
    CHECK(plan.marks[0].number == 0 && plan.marks[0].us == 0);
    CHECK(plan.marks[1].number == 2 && plan.marks[1].us == 33000);
}

static void hurries_after_a_few_that_were_drawn_over(void)
{
    rc3ds_burst_plan plan = plan_of(&THREE, 0, 0);

    rc3ds_burst_plan_lose(&plan);
    rc3ds_burst_plan_lose(&plan);
    CHECK(!rc3ds_burst_plan_hurries(&plan));
    rc3ds_burst_plan_lose(&plan);
    CHECK(rc3ds_burst_plan_hurries(&plan));
}

static void starts_over_when_one_is_lost_until_it_hurries(void)
{
    rc3ds_burst_plan plan = plan_of(&THREE, 0, 0);

    for (uint32_t lost = 1; lost <= 3; lost++) {
        rc3ds_burst_plan_keep(&plan, 10 * lost, 0);
        rc3ds_burst_plan_lose(&plan);
        CHECK(plan.kept == 0);
    }
    rc3ds_burst_plan_keep(&plan, 40, 0);
    rc3ds_burst_plan_lose(&plan);
    rc3ds_burst_plan_keep(&plan, 42, 33000);
    CHECK(plan.kept == 2 && plan.marks[1].number == 2);
}

static struct {
    const char *trouble;
    bool done;
    uint32_t ended;
    uint8_t pixels[2 * PICTURE_SIZE];
    _Alignas(8) uint8_t memory[1024];
    size_t used;
    rc3ds_burst_plan plan;
    rc3ds_burst burst;
    rc3ds_screenshot_service screenshots;
    rc3ds_route routes[RC3DS_BURST_ROUTE_COUNT];
    rc3ds_server server;
    uint8_t written[4096];
    size_t written_size;
    size_t read;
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

static const char *begin(void *context, const rc3ds_burst_request *order)
{
    (void)context;
    rc3ds_burst_plan_begin(&test.plan, order, 0, 0);
    return test.trouble;
}

static bool done(void *context)
{
    (void)context;
    return test.done;
}

static rc3ds_burst_pictures end(void *context)
{
    (void)context;
    test.ended++;
    return (rc3ds_burst_pictures){
        .pixels = test.pixels,
        .screen = {.pitch = HEIGHT * 3,
                   .width = WIDTH,
                   .height = HEIGHT,
                   .format = RC3DS_PIXEL_FORMAT_BGR8},
        .plan = &test.plan,
    };
}

static void *allocate(size_t size)
{
    size_t at = test.used;
    test.used += (size + 7) / 8 * 8;
    return test.used <= sizeof test.memory ? test.memory + at : NULL;
}

static void start(void)
{
    memset(&test, 0, sizeof test);
    const rc3ds_burst_port port = {.begin = begin, .done = done, .end = end};
    rc3ds_screenshot_service_init(&test.screenshots, (rc3ds_screen_source){.allocate = allocate});
    rc3ds_burst_init(&test.burst, &port, &test.screenshots);
    rc3ds_burst_routes(&test.burst, test.routes);
    const rc3ds_server_config server = {
        .identity = {.role = RC3DS_ROLE_PROBE},
        .routes = test.routes,
        .route_count = RC3DS_BURST_ROUTE_COUNT,
        .write = write_to_sink,
        .incoming = test.incoming,
        .outgoing = test.outgoing,
    };
    rc3ds_server_init(&test.server, &server);
}

static void ask(uint32_t id, uint16_t type, const rc3ds_layout *layout, const void *message)
{
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE + REQUEST_CAPACITY];
    size_t length = 0;
    rc3ds_message_encode(layout, message, bytes + RC3DS_FRAME_HEADER_SIZE, REQUEST_CAPACITY,
                         &length);
    const rc3ds_frame_header header = {.kind = RC3DS_FRAME_REQUEST,
                                       .type = type,
                                       .request_id = id,
                                       .payload_length = (uint32_t)length};
    rc3ds_frame_header_encode(&header, bytes);
    rc3ds_server_feed(&test.server, bytes, RC3DS_FRAME_HEADER_SIZE + length);
}

static void ask_for(uint32_t id, uint16_t pictures)
{
    const rc3ds_burst_request order = {.pictures = pictures, .quiet_ms = 2};
    ask(id, RC3DS_TYPE_BURST, &RC3DS_BURST_REQUEST_LAYOUT, &order);
}

/* Decodes the next reply and returns the id of its request, or 0 when there is none. */
static uint32_t next_reply(const rc3ds_layout *layout, void *response, uint16_t *error)
{
    rc3ds_frame_header reply = {0};
    rc3ds_error_response refused = {0};
    if (test.read == test.written_size)
        return 0;
    rc3ds_frame_header_decode(test.written + test.read, &reply);
    const uint8_t *payload = test.written + test.read + RC3DS_FRAME_HEADER_SIZE;
    test.read += RC3DS_FRAME_HEADER_SIZE + reply.payload_length;
    if (reply.type == RC3DS_TYPE_ERROR)
        rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, payload, reply.payload_length, &refused);
    else
        CHECK(rc3ds_message_decode(layout, payload, reply.payload_length, response) ==
              RC3DS_MESSAGE_OK);
    *error = refused.code;
    return reply.request_id;
}

static uint32_t next_burst(rc3ds_burst_response *response, uint16_t *error)
{
    return next_reply(&RC3DS_BURST_RESPONSE_LAYOUT, response, error);
}

static void answers_once_there_are_all(void)
{
    rc3ds_burst_response response = {0};
    uint16_t error = 0;
    start();

    ask_for(5, 1);
    rc3ds_burst_tend(&test.burst);
    CHECK(next_burst(&response, &error) == 0);

    CHECK(rc3ds_burst_plan_wants(&test.plan, 0, 2000));
    rc3ds_burst_plan_keep(&test.plan, 9, 2000);
    test.done = true;
    rc3ds_burst_tend(&test.burst);
    CHECK(next_burst(&response, &error) == 5 && error == 0);
    CHECK(response.pictures == 1 && response.presented == 1);
    CHECK(response.began && !response.hurried);
    CHECK(response.width == WIDTH && response.height == HEIGHT);
    CHECK(response.format == RC3DS_PIXEL_FORMAT_BGR8);

    rc3ds_burst_tend(&test.burst);
    CHECK(next_burst(&response, &error) == 0);
}

static void giving_up_answers_both_who_waited_and_who_gave_up(void)
{
    rc3ds_burst_response response = {0};
    uint16_t error = 0;
    start();

    ask_for(5, 2);
    ask_for(6, 0);
    CHECK(next_burst(&response, &error) == 5 && error == 0);
    CHECK(response.pictures == 0 && !response.began);
    CHECK(next_burst(&response, &error) == 6 && error == 0);
    CHECK(response.pictures == 0 && !response.began);
    CHECK(test.ended == 1);
}

static void giving_up_nothing_is_no_error(void)
{
    rc3ds_burst_response response = {.pictures = 9};
    uint16_t error = 0;
    start();

    ask_for(4, 0);
    CHECK(next_burst(&response, &error) == 4 && error == 0);
    CHECK(response.pictures == 0 && test.ended == 0);
}

static void tells_why_it_cannot_begin(void)
{
    rc3ds_burst_response response = {0};
    uint16_t error = 0;
    start();
    test.trouble = "no room";

    ask_for(4, 2);
    CHECK(next_burst(&response, &error) == 4);
    CHECK(error == RC3DS_ERROR_CODE_OPERATION_FAILED);
    test.done = true;
    rc3ds_burst_tend(&test.burst);
    CHECK(next_burst(&response, &error) == 0);
}

static void refuses_more_than_there_can_be(void)
{
    rc3ds_burst_response response = {0};
    uint16_t error = 0;
    start();

    ask_for(4, RC3DS_BURST_PICTURES_MOST + 1);
    CHECK(next_burst(&response, &error) == 4);
    CHECK(error == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
}

static void answers_nobody_once_the_host_left(void)
{
    rc3ds_burst_response response = {0};
    uint16_t error = 0;
    start();

    ask_for(5, 2);
    rc3ds_burst_abandon(&test.burst);
    test.done = true;
    rc3ds_burst_tend(&test.burst);
    CHECK(test.ended == 1);
    CHECK(next_burst(&response, &error) == 0);
}

static void take_two(void)
{
    ask_for(5, 2);
    for (size_t at = 0; at < sizeof test.pixels; at++)
        test.pixels[at] = (uint8_t)(at < PICTURE_SIZE ? at : 200);
    rc3ds_burst_plan_wants(&test.plan, 0, 2000);
    rc3ds_burst_plan_keep(&test.plan, 9, 2000);
    rc3ds_burst_plan_keep(&test.plan, 11, 35000);
    test.done = true;
    rc3ds_burst_tend(&test.burst);
    test.read = test.written_size;
}

static uint16_t ask_for_picture(uint16_t index, rc3ds_burst_picture_response *response)
{
    uint16_t error = 0;
    const rc3ds_burst_picture_request wanted = {.index = index};
    ask(8, RC3DS_TYPE_BURST_PICTURE, &RC3DS_BURST_PICTURE_REQUEST_LAYOUT, &wanted);
    CHECK(next_reply(&RC3DS_BURST_PICTURE_RESPONSE_LAYOUT, response, &error) == 8);
    return error;
}

static void gives_each_picture_as_often_as_asked(void)
{
    rc3ds_burst_picture_response first = {0};
    rc3ds_burst_picture_response second = {0};
    uint8_t decoded[PICTURE_SIZE];
    start();
    take_two();

    for (int times = 0; times < 2; times++) {
        CHECK(ask_for_picture(1, &second) == 0);
        CHECK(second.number == 2 && second.us == 33000);
        CHECK(LZ4_decompress_safe((const char *)second.data.data, (char *)decoded,
                                  (int)second.data.length, sizeof decoded) == PICTURE_SIZE);
        CHECK(decoded[0] == 200 && decoded[2] == 200 && decoded[3] == 0);
        CHECK(ask_for_picture(0, &first) == 0);
        CHECK(first.number == 0 && first.us == 0 && first.size == first.data.length);
        CHECK(LZ4_decompress_safe((const char *)first.data.data, (char *)decoded,
                                  (int)first.data.length, sizeof decoded) == PICTURE_SIZE);
        CHECK(decoded[1] == 1 && decoded[3] == 3 && decoded[4] == 3);
    }
}

static void needs_memory_to_give_one(void)
{
    rc3ds_burst_picture_response response = {0};
    start();
    take_two();
    test.used = sizeof test.memory;
    CHECK(ask_for_picture(0, &response) == RC3DS_ERROR_CODE_OPERATION_FAILED);
}

static void has_no_picture_beyond_those_kept(void)
{
    rc3ds_burst_picture_response response = {0};
    start();
    CHECK(ask_for_picture(0, &response) == RC3DS_ERROR_CODE_INVALID_STATE);
    take_two();
    CHECK(ask_for_picture(2, &response) == RC3DS_ERROR_CODE_INVALID_STATE);
}

int main(void)
{
    RUN(waits_for_the_quiet);
    RUN(starts_the_quiet_over_when_something_comes);
    RUN(goes_on_once_it_began_whatever_comes);
    RUN(keeps_as_many_as_asked_and_counts_from_the_first);
    RUN(hurries_after_a_few_that_were_drawn_over);
    RUN(starts_over_when_one_is_lost_until_it_hurries);
    RUN(answers_once_there_are_all);
    RUN(giving_up_answers_both_who_waited_and_who_gave_up);
    RUN(giving_up_nothing_is_no_error);
    RUN(tells_why_it_cannot_begin);
    RUN(refuses_more_than_there_can_be);
    RUN(answers_nobody_once_the_host_left);
    RUN(gives_each_picture_as_often_as_asked);
    RUN(needs_memory_to_give_one);
    RUN(has_no_picture_beyond_those_kept);
    return check_failures != 0;
}
