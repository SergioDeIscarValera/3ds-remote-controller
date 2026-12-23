#include "check.h"
#include "lz4.h"
#include "rc3ds/messages.h"
#include "rc3ds/probe.h"
#include "rc3ds/screen_encoder.h"

#include <stdlib.h>
#include <string.h>

enum {
    SINK_CAPACITY = 0x4000,
    REQUEST_CAPACITY = 64,
    SCREEN_BYTES = 20,
    SAMPLE_SIZE = 13,
    PACED_SIZE = 15
};

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
} sink;

typedef struct {
    _Alignas(uint32_t) uint8_t pixels[SCREEN_BYTES];
    uint32_t result;
    int looks;
} fake_screens;

typedef struct {
    uint32_t size;
    size_t asked;
    int abandoned;
} fake_card;

static struct {
    void (*work)(void *context);
    void *context;
} put_off;

typedef struct {
    rc3ds_log log;
    fake_screens screens;
    rc3ds_input input;
    rc3ds_crash crash;
    rc3ds_metrics metrics;
    rc3ds_state state;
    rc3ds_pacer pacer;
    int taken_over;
    fake_card card;
    rc3ds_file_system files;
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
    .bottom_width = 2,
    .height = 2,
    .encoding = RC3DS_SCREENSHOT_ENCODING_RAW,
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

static void draw_fake_screens(uint8_t pixels[SCREEN_BYTES])
{
    for (uint8_t index = 0; index < SCREEN_BYTES; index++)
        pixels[index] = (uint8_t)(0xA0 + index);
}

static uint32_t show(fake_screens *screens, rc3ds_screens_reader read, void *reader,
                     bool between_frames)
{
    screens->looks++;
    if (screens->result != 0)
        return screens->result;
    draw_fake_screens(screens->pixels);
    read(reader, &(rc3ds_screens){
                     .top = {screens->pixels, 6, 2, 2, RC3DS_PIXEL_FORMAT_BGR8},
                     .bottom = {screens->pixels + 12, 4, 2, 2, RC3DS_PIXEL_FORMAT_RGB565},
                     .between_frames = between_frames,
                 });
    return 0;
}

static uint32_t show_fake_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    return show(context, read, reader, true);
}

static uint32_t glance_at_fake_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    return show(context, read, reader, false);
}

static void put_work_off(void (*work)(void *context), void *context)
{
    put_off.work = work;
    put_off.context = context;
}

static void do_the_work_left(void)
{
    void (*work)(void *context) = put_off.work;
    put_off.work = NULL;
    if (work != NULL)
        work(put_off.context);
}

static void read_fake_memory(void *context, rc3ds_memory_status_response *out)
{
    (void)context;
    *out = (rc3ds_memory_status_response){
        .heap_used = 1,
        .heap_size = 2,
        .linear_free = 3,
        .linear_size = 4,
        .vram_free = 5,
    };
}

static void count_take_over(void *context)
{
    ++*(int *)context;
}

static rc3ds_platform_result begin_writing(void *context, const char *path)
{
    (void)context;
    (void)path;
    return RC3DS_PLATFORM_OK;
}

static void abandon_writing(void *context)
{
    ((fake_card *)context)->abandoned++;
}

static rc3ds_platform_result read_nines(void *context, const char *path, uint32_t offset,
                                        uint8_t *out, size_t capacity, size_t *read,
                                        uint32_t *file_size)
{
    fake_card *card = context;
    (void)path;
    card->asked = capacity;
    *file_size = card->size;
    *read = card->size - offset;
    memset(out, 9, *read);
    return RC3DS_PLATFORM_OK;
}

static void start(fixture *test)
{
    static const rc3ds_spare_time spare = {put_work_off, do_the_work_left};
    memset(test, 0, sizeof *test);
    put_off.work = NULL;
    rc3ds_log_init(&test->log);
    rc3ds_input_init(&test->input, (rc3ds_lock){NULL, NULL, NULL});
    rc3ds_crash_init(&test->crash);
    rc3ds_metrics_init(&test->metrics, 1000000u);
    rc3ds_pacer_init(&test->pacer);
    test->files = (rc3ds_file_system){.context = &test->card,
                                      .write_begin = begin_writing,
                                      .write_abort = abandon_writing,
                                      .read = read_nines};
    rc3ds_probe_config probe = {
        .log = &test->log,
        .screens = {show_fake_screens, &test->screens, malloc, glance_at_fake_screens, &spare},
        .input = &test->input,
        .crash = &test->crash,
        .metrics = &test->metrics,
        .memory = {read_fake_memory, NULL},
        .state = &test->state,
        .pacer = &test->pacer,
        .recording = {.context = &test->taken_over, .take_over = count_take_over},
        .files = &test->files,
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

static rc3ds_frame_header take_screenshot(fixture *test, uint8_t encoding)
{
    rc3ds_screenshot_request request = {.encoding = encoding};
    return exchange(test, RC3DS_TYPE_SCREENSHOT, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &request);
}

static rc3ds_span read_screenshot(fixture *test, uint32_t offset, uint32_t length,
                                  rc3ds_frame_header *reply)
{
    rc3ds_screenshot_read_request request = {.offset = offset, .length = length};
    rc3ds_screenshot_read_response response = {0};

    *reply =
        exchange(test, RC3DS_TYPE_SCREENSHOT_READ, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &request);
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

    reply = take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_RAW);
    CHECK(reply.type == RC3DS_TYPE_SCREENSHOT);
    CHECK(decode_reply(&test, &reply, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &layout));
    CHECK(memcmp(&layout, &SCREEN_LAYOUT, sizeof layout) == 0);

    rc3ds_span bytes = read_screenshot(&test, 3, 4, &reply);
    const uint8_t expected[] = {0xA3, 0xA4, 0xA5, 0xA6};
    CHECK(bytes.length == 4 && memcmp(bytes.data, expected, 4) == 0);
    CHECK(test.screens.looks == 1);
}

static void a_read_stops_at_the_end_of_the_screenshot(void)
{
    static fixture test;
    rc3ds_frame_header reply;
    start(&test);
    take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_RAW);

    CHECK(read_screenshot(&test, 18, 100, &reply).length == 2);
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

    take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_RAW);
    test.screens.result = 0xD8E007F7u;
    reply = take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_RAW);
    CHECK(decode_reply(&test, &reply, &RC3DS_ERROR_RESPONSE_LAYOUT, &error));
    CHECK(error.code == RC3DS_ERROR_CODE_OPERATION_FAILED && error.platform_result == 0xD8E007F7u);

    read_screenshot(&test, 0, 1, &reply);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_STATE);
}

static void an_lz4_delta_screenshot_decodes_to_the_screens(void)
{
    static fixture test;
    rc3ds_screenshot_response layout = {0};
    rc3ds_frame_header reply;
    uint8_t pixels[SCREEN_BYTES];
    _Alignas(uint32_t) uint8_t drawn[SCREEN_BYTES];
    start(&test);

    reply = take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA);
    CHECK(decode_reply(&test, &reply, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &layout));
    CHECK(layout.encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA);
    rc3ds_span encoded = read_screenshot(&test, 0, layout.size, &reply);
    CHECK(encoded.length == layout.size);

    CHECK(LZ4_decompress_safe((const char *)encoded.data, (char *)pixels, (int)encoded.length,
                              SCREEN_BYTES) == SCREEN_BYTES);
    draw_fake_screens(drawn);
    rc3ds_pixels_difference(drawn, drawn, 12, 3);
    rc3ds_pixels_difference(drawn + 12, drawn + 12, 8, 2);
    CHECK(memcmp(pixels, drawn, SCREEN_BYTES) == 0);
}

static rc3ds_screen_changes_response take_changes(fixture *test, uint32_t since)
{
    rc3ds_screen_changes_request request = {.since = since};
    rc3ds_screen_changes_response response = {0};
    rc3ds_frame_header reply =
        exchange(test, RC3DS_TYPE_SCREEN_CHANGES, &RC3DS_SCREEN_CHANGES_REQUEST_LAYOUT, &request);
    CHECK(reply.type == RC3DS_TYPE_SCREEN_CHANGES);
    CHECK(decode_reply(test, &reply, &RC3DS_SCREEN_CHANGES_RESPONSE_LAYOUT, &response));
    return response;
}

static void the_changes_of_the_screens_come_with_the_picture_they_lead_to(void)
{
    static fixture test;
    start(&test);

    rc3ds_screen_changes_response first = take_changes(&test, 0);
    CHECK(first.picture != 0 && first.top_width == 2 && first.height == 2);
    CHECK(first.between_frames == 1);
    CHECK(first.stripes.length == 1 && first.stripes.data[0] == 3);
    CHECK(first.size > 0 && first.size == first.data.length);

    rc3ds_screen_changes_response next = take_changes(&test, first.picture);
    CHECK(next.picture != 0 && next.stripes.data[0] == 3);
}

static void ask_at_leisure(fixture *test)
{
    rc3ds_screen_changes_request request = {.at_leisure = 1};
    exchange(test, RC3DS_TYPE_SCREEN_CHANGES, &RC3DS_SCREEN_CHANGES_REQUEST_LAYOUT, &request);
    CHECK(test->written.size == 0 && test->screens.looks == 0);
}

/* The reply that was written first since the last request. */
static rc3ds_frame_header first_reply(const fixture *test)
{
    rc3ds_frame_header reply = {0};
    rc3ds_frame_header_decode(test->written.bytes, &reply);
    return reply;
}

static void a_picture_at_leisure_is_answered_once_the_game_has_time_for_it(void)
{
    static fixture test;
    start(&test);

    ask_at_leisure(&test);
    rc3ds_frame_header other = exchange(&test, RC3DS_TYPE_CRASH_REPORT, NULL, NULL);
    CHECK(other.type == RC3DS_TYPE_CRASH_REPORT && test.screens.looks == 0);
    test.written.size = 0;
    do_the_work_left();

    rc3ds_screen_changes_response response = {0};
    rc3ds_frame_header reply = first_reply(&test);
    CHECK(reply.type == RC3DS_TYPE_SCREEN_CHANGES && test.screens.looks == 1);
    CHECK(decode_reply(&test, &reply, &RC3DS_SCREEN_CHANGES_RESPONSE_LAYOUT, &response));
    CHECK(response.picture != 0 && response.between_frames == 0 && response.stripes.data[0] == 3);
}

static void a_picture_in_the_making_is_answered_before_the_next_is_taken(void)
{
    static fixture test;
    start(&test);

    ask_at_leisure(&test);
    rc3ds_frame_header reply = take_screenshot(&test, RC3DS_SCREENSHOT_ENCODING_RAW);
    CHECK(reply.type == RC3DS_TYPE_SCREEN_CHANGES && test.screens.looks == 2);
}

static void a_host_that_leaves_has_no_work_left_behind(void)
{
    static fixture test;
    start(&test);

    ask_at_leisure(&test);
    rc3ds_probe_host_leaves(&test.probe);

    CHECK(put_off.work == NULL && test.screens.looks == 1);
}

static void a_game_gives_a_file_of_the_card(void)
{
    static fixture test;
    start(&test);
    test.card.size = 100;
    rc3ds_file_read_request request = {
        .path = {(const uint8_t *)"/f", 2}, .offset = 60, .length = UINT32_MAX};
    rc3ds_file_read_response response = {0};

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_FILE_READ, &RC3DS_FILE_READ_REQUEST_LAYOUT, &request);

    CHECK(decode_reply(&test, &reply, &RC3DS_FILE_READ_RESPONSE_LAYOUT, &response));
    CHECK(response.file_size == 100 && response.data.length == 40 && response.data.data[39] == 9);
    CHECK(test.card.asked == RC3DS_LOG_CAPACITY);
}

static void a_host_that_leaves_abandons_its_file(void)
{
    static fixture test;
    start(&test);
    rc3ds_file_write_begin_request request = {.path = {(const uint8_t *)"/f", 2}, .size = 4};
    exchange(&test, RC3DS_TYPE_FILE_WRITE_BEGIN, &RC3DS_FILE_WRITE_BEGIN_REQUEST_LAYOUT, &request);

    rc3ds_probe_host_leaves(&test.probe);
    rc3ds_probe_host_leaves(&test.probe);

    CHECK(test.card.abandoned == 1);
}

static void a_picture_at_leisure_that_fails_tells_why(void)
{
    static fixture test;
    start(&test);
    test.screens.result = 0xC8804478u;

    ask_at_leisure(&test);
    do_the_work_left();

    rc3ds_frame_header reply = first_reply(&test);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_OPERATION_FAILED);
}

static void an_unknown_encoding_is_refused_before_reading_the_screens(void)
{
    static fixture test;
    start(&test);

    rc3ds_frame_header reply = take_screenshot(&test, 2);

    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    CHECK(test.screens.looks == 0);
}

static rc3ds_frame_header play_one_step(fixture *test, uint16_t frames, uint32_t extra_bytes)
{
    uint8_t steps[RC3DS_INPUT_STEP_SIZE + 4] = {0};
    size_t written = 0;
    rc3ds_input_step step = {.keys = 1, .frames = frames};
    rc3ds_message_encode(&RC3DS_INPUT_STEP_LAYOUT, &step, steps, sizeof steps, &written);
    rc3ds_input_play_request request = {.steps = {steps, (uint32_t)(written + extra_bytes)}};
    return exchange(test, RC3DS_TYPE_INPUT_PLAY, &RC3DS_INPUT_PLAY_REQUEST_LAYOUT, &request);
}

static void played_input_shows_in_the_status_until_the_game_scans_it(void)
{
    static fixture test;
    rc3ds_input_status_response status = {0};
    rc3ds_pad real = {0};
    start(&test);

    CHECK(play_one_step(&test, 3, 0).type == RC3DS_TYPE_INPUT_PLAY);
    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_INPUT_STATUS, NULL, NULL);
    CHECK(decode_reply(&test, &reply, &RC3DS_INPUT_STATUS_RESPONSE_LAYOUT, &status));
    CHECK(status.remaining_frames == 3 && status.scans == 0);

    rc3ds_input_scan(&test.input, &real);
    reply = exchange(&test, RC3DS_TYPE_INPUT_STATUS, NULL, NULL);
    CHECK(decode_reply(&test, &reply, &RC3DS_INPUT_STATUS_RESPONSE_LAYOUT, &status));
    CHECK(status.remaining_frames == 2 && status.scans == 1);
    CHECK(rc3ds_input_pad(&test.input)->held == 1);
}

static void input_that_cannot_play_is_refused_with_the_reason(void)
{
    static fixture test;
    start(&test);

    rc3ds_frame_header reply = play_one_step(&test, 0, 0);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    reply = play_one_step(&test, 1, 3);
    CHECK(error_code_of(&test, &reply) == RC3DS_ERROR_CODE_MALFORMED_PAYLOAD);
}

static void the_crash_report_says_none_then_the_crash(void)
{
    static fixture test;
    rc3ds_crash_report_response report = {0};
    rc3ds_registers registers = {.pc = 0x00100200};
    const uint8_t stack[] = {0xAA, 0xBB};
    start(&test);

    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_CRASH_REPORT, NULL, NULL);
    CHECK(decode_reply(&test, &reply, &RC3DS_CRASH_REPORT_RESPONSE_LAYOUT, &report));
    CHECK(report.kind == RC3DS_CRASH_KIND_NONE);

    rc3ds_crash_record(&test.crash, RC3DS_CRASH_KIND_ASSERTION, 0, 0, &registers, "main.c:3", stack,
                       sizeof stack);
    reply = exchange(&test, RC3DS_TYPE_CRASH_REPORT, NULL, NULL);
    CHECK(decode_reply(&test, &reply, &RC3DS_CRASH_REPORT_RESPONSE_LAYOUT, &report));
    CHECK(report.kind == RC3DS_CRASH_KIND_ASSERTION && report.pc == 0x00100200);
    CHECK(report.message.length == 8 && memcmp(report.message.data, "main.c:3", 8) == 0);
    CHECK(report.stack.length == 2 && report.stack.data[1] == 0xBB);
}

static rc3ds_metrics_read_response read_metrics(fixture *test, uint32_t cursor)
{
    rc3ds_metrics_read_request request = {.cursor = cursor};
    rc3ds_metrics_read_response response = {0};
    rc3ds_frame_header reply =
        exchange(test, RC3DS_TYPE_METRICS_READ, &RC3DS_METRICS_READ_REQUEST_LAYOUT, &request);
    CHECK(decode_reply(test, &reply, &RC3DS_METRICS_READ_RESPONSE_LAYOUT, &response));
    return response;
}

static rc3ds_frame_sample sample_at(rc3ds_span frames, uint32_t index)
{
    rc3ds_frame_sample sample = {0};
    CHECK(rc3ds_message_decode(&RC3DS_FRAME_SAMPLE_LAYOUT, frames.data + index * SAMPLE_SIZE,
                               SAMPLE_SIZE, &sample) == RC3DS_MESSAGE_OK);
    return sample;
}

static void serves_the_frames_from_a_cursor(void)
{
    static fixture test;
    start(&test);
    for (uint64_t now = 0; now <= 3000; now += 1000) {
        rc3ds_metrics_frame(&test.metrics, now, (uint32_t)now / 4u);
        rc3ds_metrics_wait_begin(&test.metrics, now + 100);
        rc3ds_metrics_wait_end(&test.metrics, now + 400);
    }

    rc3ds_metrics_read_response response = read_metrics(&test, 1);

    CHECK(response.start == 1 && response.next == 3);
    CHECK(response.frames.length == 2 * SAMPLE_SIZE);
    rc3ds_frame_sample second = sample_at(response.frames, 0);
    CHECK(second.frame_us == 1000 && second.cpu_us == 700 && second.gpu_us == 250);
}

static void serves_the_frames_with_the_refreshes_they_took(void)
{
    static fixture test;
    rc3ds_frames_read_request request = {.cursor = 1};
    rc3ds_frames_read_response response = {0};
    rc3ds_paced_frame last = {0};
    start(&test);
    for (uint64_t frame = 0; frame < 4; frame++) {
        rc3ds_metrics_frame(&test.metrics, frame * 2 * RC3DS_REFRESH_US, 0);
        rc3ds_metrics_refreshed(&test.metrics, 5000 + frame * 2 * RC3DS_REFRESH_US, 1);
    }

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_FRAMES_READ, &RC3DS_FRAMES_READ_REQUEST_LAYOUT, &request);

    CHECK(decode_reply(&test, &reply, &RC3DS_FRAMES_READ_RESPONSE_LAYOUT, &response));
    CHECK(response.start == 1 && response.next == 3);
    CHECK(response.frames.length == 2 * PACED_SIZE);
    CHECK(rc3ds_message_decode(&RC3DS_PACED_FRAME_LAYOUT, response.frames.data + PACED_SIZE,
                               PACED_SIZE, &last) == RC3DS_MESSAGE_OK);
    CHECK(last.frame_us == 2 * RC3DS_REFRESH_US && last.due == 1 && last.took == 2);
}

static void every_kept_frame_fits_in_one_reply(void)
{
    static fixture test;
    start(&test);
    for (uint64_t frame = 0; frame <= RC3DS_METRICS_FRAMES + 5; frame++)
        rc3ds_metrics_frame(&test.metrics, frame * 16713, 0);

    rc3ds_metrics_read_response response = read_metrics(&test, 0);

    CHECK(response.start == 5 && response.next == RC3DS_METRICS_FRAMES + 5);
    CHECK(response.frames.length == RC3DS_METRICS_FRAMES * SAMPLE_SIZE);
    CHECK(sample_at(response.frames, RC3DS_METRICS_FRAMES - 1).frame_us == 16713);
}

static void tells_the_slowest_frame_of_a_recording(void)
{
    static fixture test;
    rc3ds_slowest_frame_request wanted = {.first = 10, .last = 20};
    rc3ds_slowest_frame_response slowest = {0};
    start(&test);
    rc3ds_metrics_frame(&test.metrics, 0, 0);
    rc3ds_metrics_frame(&test.metrics, 5000, 0);
    rc3ds_metrics_name(&test.metrics, 12);

    rc3ds_frame_header reply =
        exchange(&test, RC3DS_TYPE_SLOWEST_FRAME, &RC3DS_SLOWEST_FRAME_REQUEST_LAYOUT, &wanted);

    CHECK(decode_reply(&test, &reply, &RC3DS_SLOWEST_FRAME_RESPONSE_LAYOUT, &slowest));
    CHECK(slowest.frame == 12 && slowest.cpu_us == 5000 && slowest.timed == 1);
}

static void the_memory_comes_from_its_source(void)
{
    static fixture test;
    rc3ds_memory_status_response memory = {0};
    start(&test);

    rc3ds_frame_header reply = exchange(&test, RC3DS_TYPE_MEMORY_STATUS, NULL, NULL);

    CHECK(decode_reply(&test, &reply, &RC3DS_MEMORY_STATUS_RESPONSE_LAYOUT, &memory));
    CHECK(memory.heap_used == 1 && memory.heap_size == 2 && memory.linear_free == 3);
    CHECK(memory.linear_size == 4 && memory.vram_free == 5);
}

static rc3ds_state_read_response read_state(fixture *test)
{
    rc3ds_state_read_response response = {0};
    rc3ds_frame_header reply = exchange(test, RC3DS_TYPE_STATE_READ, NULL, NULL);
    CHECK(decode_reply(test, &reply, &RC3DS_STATE_READ_RESPONSE_LAYOUT, &response));
    return response;
}

static uint32_t little_endian_u16(const uint8_t *bytes)
{
    return (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8;
}

/* Decodes the first state_value record of values, whose size its two text lengths give. */
static bool next_value(rc3ds_span *values, rc3ds_state_value *value)
{
    if (values->length < 2)
        return false;
    uint32_t name_end = 2 + little_endian_u16(values->data);
    if (values->length < name_end + 7)
        return false;
    uint32_t used = name_end + 7 + little_endian_u16(values->data + name_end + 5);
    if (values->length < used || rc3ds_message_decode(&RC3DS_STATE_VALUE_LAYOUT, values->data, used,
                                                      value) != RC3DS_MESSAGE_OK)
        return false;
    values->data += used;
    values->length -= used;
    return true;
}

static bool span_is(rc3ds_span span, const char *text)
{
    return span.length == strlen(text) && memcmp(span.data, text, span.length) == 0;
}

static void the_state_has_no_values_before_the_first_frame(void)
{
    static fixture test;
    int32_t score = 3;
    start(&test);
    rc3ds_state_watch_value(&test.state, "score", RC3DS_STATE_KIND_I32, &score, 0);

    rc3ds_state_read_response response = read_state(&test);

    CHECK(response.frame == 0 && response.values.length == 0);
}

static void the_state_serves_each_value_by_name_from_the_last_frame(void)
{
    static fixture test;
    int32_t score = -3;
    char scene[] = "title";
    rc3ds_state_value value = {0};
    start(&test);
    rc3ds_state_watch_value(&test.state, "score", RC3DS_STATE_KIND_I32, &score, 0);
    rc3ds_state_watch_value(&test.state, "scene", RC3DS_STATE_KIND_TEXT, scene, sizeof scene);
    rc3ds_state_frame(&test.state, 0);
    score = 12;
    rc3ds_state_frame(&test.state, 1);

    rc3ds_state_read_response response = read_state(&test);

    CHECK(response.frame == 1);
    CHECK(next_value(&response.values, &value) && span_is(value.name, "score"));
    CHECK(value.kind == RC3DS_STATE_KIND_I32 && value.number == 12 && value.text.length == 0);
    CHECK(next_value(&response.values, &value) && span_is(value.name, "scene"));
    CHECK(value.kind == RC3DS_STATE_KIND_TEXT && span_is(value.text, "title"));
    CHECK(response.values.length == 0);
}

static rc3ds_frame_header order_frames(fixture *test, uint8_t action, uint32_t frames,
                                       rc3ds_frame_control_response *response)
{
    rc3ds_frame_control_request order = {.action = action, .frames = frames};
    rc3ds_frame_header reply =
        exchange(test, RC3DS_TYPE_FRAME_CONTROL, &RC3DS_FRAME_CONTROL_REQUEST_LAYOUT, &order);
    if (reply.type == RC3DS_TYPE_FRAME_CONTROL)
        CHECK(decode_reply(test, &reply, &RC3DS_FRAME_CONTROL_RESPONSE_LAYOUT, response));
    return reply;
}

static void frame_orders_reach_the_pacer_and_answer_with_its_status(void)
{
    static fixture test;
    rc3ds_frame_control_response response = {0};
    start(&test);
    rc3ds_pacer_frame(&test.pacer);
    rc3ds_pacer_frame(&test.pacer);

    order_frames(&test, RC3DS_FRAME_ACTION_PAUSE, 0, &response);
    CHECK(response.held == 0 && response.frame == 1 && response.to_run == 0);
    CHECK(rc3ds_pacer_frame(&test.pacer));
    order_frames(&test, RC3DS_FRAME_ACTION_STATUS, 0, &response);
    CHECK(response.held == 1 && response.frame == 2 && response.to_run == 0);
    order_frames(&test, RC3DS_FRAME_ACTION_STEP, 5, &response);
    CHECK(response.held == 1 && response.to_run == 5);
    order_frames(&test, RC3DS_FRAME_ACTION_RUN, 0, &response);
    CHECK(response.to_run == RC3DS_PACER_FREE);
}

static void a_host_that_plays_ends_a_replay_and_one_that_steps_does_not(void)
{
    fixture test;
    rc3ds_frame_control_response response = {0};
    start(&test);

    order_frames(&test, RC3DS_FRAME_ACTION_PAUSE, 0, &response);
    order_frames(&test, RC3DS_FRAME_ACTION_STEP, 5, &response);
    CHECK(test.taken_over == 0);
    order_frames(&test, RC3DS_FRAME_ACTION_RUN, 0, &response);
    CHECK(test.taken_over == 1);
    play_one_step(&test, 0, 1);
    CHECK(test.taken_over == 1);
    play_one_step(&test, 3, 0);
    CHECK(test.taken_over == 2);
}

static void a_step_of_no_frames_or_an_unknown_order_is_refused(void)
{
    static fixture test;
    rc3ds_frame_control_response response = {0};
    start(&test);

    rc3ds_frame_header none = order_frames(&test, RC3DS_FRAME_ACTION_STEP, 0, &response);
    CHECK(error_code_of(&test, &none) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    rc3ds_frame_header endless =
        order_frames(&test, RC3DS_FRAME_ACTION_STEP, RC3DS_PACER_FREE, &response);
    CHECK(error_code_of(&test, &endless) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);
    rc3ds_frame_header unknown = order_frames(&test, 9, 1, &response);
    CHECK(error_code_of(&test, &unknown) == RC3DS_ERROR_CODE_INVALID_ARGUMENT);

    CHECK(rc3ds_pacer_status_now(&test.pacer).to_run == RC3DS_PACER_FREE);
}

int main(void)
{
    RUN(a_stop_request_is_answered_and_raises_the_flag);
    RUN(a_malformed_stop_is_refused_and_changes_nothing);
    RUN(serves_the_log_from_a_cursor);
    RUN(a_screenshot_describes_the_screens_and_serves_their_bytes);
    RUN(a_read_stops_at_the_end_of_the_screenshot);
    RUN(nothing_is_served_before_a_screenshot_or_after_a_failed_one);
    RUN(an_lz4_delta_screenshot_decodes_to_the_screens);
    RUN(the_changes_of_the_screens_come_with_the_picture_they_lead_to);
    RUN(a_picture_at_leisure_is_answered_once_the_game_has_time_for_it);
    RUN(a_picture_in_the_making_is_answered_before_the_next_is_taken);
    RUN(a_host_that_leaves_has_no_work_left_behind);
    RUN(a_game_gives_a_file_of_the_card);
    RUN(a_host_that_leaves_abandons_its_file);
    RUN(a_picture_at_leisure_that_fails_tells_why);
    RUN(an_unknown_encoding_is_refused_before_reading_the_screens);
    RUN(played_input_shows_in_the_status_until_the_game_scans_it);
    RUN(input_that_cannot_play_is_refused_with_the_reason);
    RUN(the_crash_report_says_none_then_the_crash);
    RUN(serves_the_frames_from_a_cursor);
    RUN(serves_the_frames_with_the_refreshes_they_took);
    RUN(every_kept_frame_fits_in_one_reply);
    RUN(tells_the_slowest_frame_of_a_recording);
    RUN(the_memory_comes_from_its_source);
    RUN(the_state_has_no_values_before_the_first_frame);
    RUN(the_state_serves_each_value_by_name_from_the_last_frame);
    RUN(frame_orders_reach_the_pacer_and_answer_with_its_status);
    RUN(a_host_that_plays_ends_a_replay_and_one_that_steps_does_not);
    RUN(a_step_of_no_frames_or_an_unknown_order_is_refused);
    return check_failures == 0 ? 0 : 1;
}
