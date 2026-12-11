#include "check.h"
#include "rc3ds/agent.h"
#include "rc3ds/launch.h"
#include "rc3ds/messages.h"

#include <string.h>

enum { SINK_CAPACITY = 1024, WRITTEN_CAPACITY = 64, CLOCK_STEP_MS = 10, SCREEN_BYTES = 10 };

static const uint32_t PLATFORM_FAILURE = 0xC8E083FC;
static const uint64_t TITLE_ID = 0x000400000F3D5000;
static const uint64_t AGENT_TITLE_ID = 0x000400000F3D5A00;

typedef struct {
    uint32_t clock_ms;
    rc3ds_platform_result begin_result;
    rc3ds_platform_result write_result;
    rc3ds_platform_result finish_result;
    rc3ds_platform_result title_result;
    rc3ds_platform_result info_result;
    int begins;
    int finishes;
    int aborts;
    uint8_t written[WRITTEN_CAPACITY];
    size_t written_size;
    uint64_t launched;
    uint8_t launched_flags;
    uint64_t deleted;
    int file_writes_begun;
    int file_writes_abandoned;
    uint8_t screens[SCREEN_BYTES];
} fake_platform;

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
    size_t read_position;
} sink;

typedef struct {
    fake_platform fake;
    rc3ds_platform platform;
    rc3ds_file_system files;
    rc3ds_agent agent;
    rc3ds_server server;
    sink written;
} fixture;

typedef struct {
    rc3ds_frame_header header;
    const uint8_t *payload;
} response;

static uint32_t fake_now(void *context)
{
    fake_platform *fake = context;
    fake->clock_ms += CLOCK_STEP_MS;
    return fake->clock_ms;
}

static void fake_random(void *context, uint8_t *out, size_t size)
{
    (void)context;
    for (size_t index = 0; index < size; index++)
        out[index] = (uint8_t)(index + 1);
}

static rc3ds_platform_result fake_device_info(void *context, rc3ds_device_info *info)
{
    fake_platform *fake = context;
    info->model = 1;
    info->battery_percent = 80;
    info->wifi_strength = 3;
    info->luma_version = 0x0D040000;
    info->sd_free_bytes = 0x100000000;
    info->sd_total_bytes = 0x200000000;
    strcpy(info->system_version, "11.17.0-50E");
    return fake->info_result;
}

static rc3ds_platform_result fake_install_begin(void *context)
{
    fake_platform *fake = context;
    fake->begins++;
    fake->written_size = 0;
    return fake->begin_result;
}

static rc3ds_platform_result fake_install_write(void *context, const uint8_t *data, size_t size)
{
    fake_platform *fake = context;
    if (fake->write_result != RC3DS_PLATFORM_OK)
        return fake->write_result;
    memcpy(fake->written + fake->written_size, data, size);
    fake->written_size += size;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_install_finish(void *context)
{
    fake_platform *fake = context;
    fake->finishes++;
    return fake->finish_result;
}

static void fake_install_abort(void *context)
{
    ((fake_platform *)context)->aborts++;
}

static rc3ds_platform_result fake_title_delete(void *context, uint64_t title_id)
{
    fake_platform *fake = context;
    fake->deleted = title_id;
    return fake->title_result;
}

static rc3ds_platform_result fake_title_launch(void *context, uint64_t title_id, uint8_t flags)
{
    fake_platform *fake = context;
    fake->launched = title_id;
    fake->launched_flags = flags;
    return fake->title_result;
}

static rc3ds_platform_result fake_file_write_begin(void *context, const char *path)
{
    (void)path;
    ((fake_platform *)context)->file_writes_begun++;
    return RC3DS_PLATFORM_OK;
}

static void fake_file_write_abort(void *context)
{
    ((fake_platform *)context)->file_writes_abandoned++;
}

static const rc3ds_screenshot_response SCREEN_LAYOUT = {
    .top_format = RC3DS_PIXEL_FORMAT_BGR8,
    .top_width = 2,
    .bottom_format = RC3DS_PIXEL_FORMAT_RGB565,
    .bottom_width = 2,
    .height = 1,
    .encoding = RC3DS_SCREENSHOT_ENCODING_RAW,
    .size = SCREEN_BYTES,
};

static uint32_t fake_capture_screens(void *context, rc3ds_screenshot *out)
{
    fake_platform *fake = context;
    for (uint8_t index = 0; index < SCREEN_BYTES; index++)
        fake->screens[index] = (uint8_t)(0xA0 + index);
    out->layout = SCREEN_LAYOUT;
    out->pixels = fake->screens;
    return 0;
}

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *out = context;
    if (out->size + size > SINK_CAPACITY)
        return false;
    memcpy(out->bytes + out->size, data, size);
    out->size += size;
    return true;
}

static void start(fixture *test)
{
    static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];

    memset(test, 0, sizeof *test);
    test->platform = (rc3ds_platform){
        .context = &test->fake,
        .now_ms = fake_now,
        .random = fake_random,
        .device_info = fake_device_info,
        .install_begin = fake_install_begin,
        .install_write = fake_install_write,
        .install_finish = fake_install_finish,
        .install_abort = fake_install_abort,
        .title_delete = fake_title_delete,
        .title_launch = fake_title_launch,
        .capture_screens = fake_capture_screens,
    };
    test->files = (rc3ds_file_system){
        .context = &test->fake,
        .write_begin = fake_file_write_begin,
        .write_abort = fake_file_write_abort,
    };
    rc3ds_agent_init(&test->agent, &test->platform, &test->files, AGENT_TITLE_ID);
    rc3ds_server_config config = {
        .routes = test->agent.routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = &test->written,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&test->server, &config);
}

static response call(fixture *test, const rc3ds_layout *layout, const void *message)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + 128];
    size_t payload_length = 0;
    response reply = {0};
    sink *written = &test->written;

    rc3ds_message_encode(layout, message, frame + RC3DS_FRAME_HEADER_SIZE, 128, &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = layout->message_type,
        .request_id = 1,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + payload_length);

    rc3ds_frame_header_decode(written->bytes + written->read_position, &reply.header);
    reply.payload = written->bytes + written->read_position + RC3DS_FRAME_HEADER_SIZE;
    written->read_position += RC3DS_FRAME_HEADER_SIZE + reply.header.payload_length;
    return reply;
}

static bool is_error(const response *reply, uint16_t code, uint32_t platform_result)
{
    rc3ds_error_response error = {0};
    return reply->header.type == RC3DS_TYPE_ERROR &&
           rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, reply->payload,
                                reply->header.payload_length, &error) == RC3DS_MESSAGE_OK &&
           error.code == code && error.platform_result == platform_result;
}

static bool is_empty_reply(const response *reply, uint16_t type)
{
    return reply->header.type == type && reply->header.payload_length == 0;
}

static response begin_title(fixture *test, uint32_t size, uint64_t title_id)
{
    rc3ds_install_begin_request request = {.size = size, .title_id = title_id};
    return call(test, &RC3DS_INSTALL_BEGIN_REQUEST_LAYOUT, &request);
}

static response begin(fixture *test, uint32_t size)
{
    return begin_title(test, size, TITLE_ID);
}

static response chunk(fixture *test, const char *data)
{
    rc3ds_install_chunk_request request = {{(const uint8_t *)data, (uint32_t)strlen(data)}};
    return call(test, &RC3DS_INSTALL_CHUNK_REQUEST_LAYOUT, &request);
}

static response finish(fixture *test)
{
    return call(test, &RC3DS_INSTALL_FINISH_REQUEST_LAYOUT, NULL);
}

static rc3ds_install_finish_response install_whole(fixture *test, uint64_t title_id)
{
    rc3ds_install_finish_response finished = {0};
    begin_title(test, 4, title_id);
    chunk(test, "1234");
    response reply = finish(test);
    CHECK(rc3ds_message_decode(&RC3DS_INSTALL_FINISH_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &finished) == RC3DS_MESSAGE_OK);
    return finished;
}

static void reports_the_device_state(void)
{
    fixture test;
    rc3ds_device_info_response info = {0};
    start(&test);

    response reply = call(&test, &RC3DS_DEVICE_INFO_REQUEST_LAYOUT, NULL);

    CHECK(reply.header.type == RC3DS_TYPE_DEVICE_INFO);
    CHECK(rc3ds_message_decode(&RC3DS_DEVICE_INFO_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &info) == RC3DS_MESSAGE_OK);
    CHECK(info.model == 1 && info.battery_percent == 80 && info.wifi_strength == 3);
    CHECK(info.luma_version == 0x0D040000);
    CHECK(info.sd_free_bytes == 0x100000000 && info.sd_total_bytes == 0x200000000);
    CHECK(info.system_version.length == 11);
    CHECK(memcmp(info.system_version.data, "11.17.0-50E", 11) == 0);
}

static void installs_a_title_sent_in_chunks(void)
{
    fixture test;
    rc3ds_install_chunk_response progress = {0};
    rc3ds_install_finish_response timing = {0};
    start(&test);

    response reply = begin(&test, 10);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_INSTALL_BEGIN));
    reply = chunk(&test, "01234");
    reply = chunk(&test, "56789");
    CHECK(rc3ds_message_decode(&RC3DS_INSTALL_CHUNK_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &progress) == RC3DS_MESSAGE_OK);
    CHECK(progress.received == 10);
    reply = finish(&test);

    CHECK(rc3ds_message_decode(&RC3DS_INSTALL_FINISH_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &timing) == RC3DS_MESSAGE_OK);
    CHECK(timing.write_ms == CLOCK_STEP_MS && timing.finish_ms == CLOCK_STEP_MS);
    CHECK(test.fake.begins == 1 && test.fake.finishes == 1 && test.fake.aborts == 0);
    CHECK(test.fake.written_size == 10 && memcmp(test.fake.written, "0123456789", 10) == 0);
    CHECK(!test.agent.install.active);
    CHECK(timing.relaunching == 0 && test.fake.launched == 0);
}

static void installing_itself_launches_the_new_build_once_replied(void)
{
    fixture test;
    start(&test);

    rc3ds_install_finish_response finished = install_whole(&test, AGENT_TITLE_ID);

    CHECK(finished.relaunching == 1);
    CHECK(test.fake.launched == AGENT_TITLE_ID && test.fake.launched_flags == RC3DS_LAUNCH_UPDATED);
    CHECK(test.agent.updating);
}

static void says_so_when_the_new_build_cannot_be_launched(void)
{
    fixture test;
    start(&test);
    test.fake.title_result = PLATFORM_FAILURE;

    rc3ds_install_finish_response finished = install_whole(&test, AGENT_TITLE_ID);

    CHECK(finished.relaunching == 0 && test.fake.finishes == 1);
}

static void a_failed_install_of_itself_launches_nothing(void)
{
    fixture test;
    start(&test);
    test.fake.finish_result = PLATFORM_FAILURE;
    begin_title(&test, 4, AGENT_TITLE_ID);
    chunk(&test, "1234");

    response reply = finish(&test);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(test.fake.launched == 0);
}

static void refuses_chunks_and_finish_without_a_begin(void)
{
    fixture test;
    start(&test);

    response reply = chunk(&test, "data");
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    reply = finish(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));

    CHECK(test.fake.written_size == 0 && test.fake.finishes == 0);
}

static void refuses_a_second_begin_and_an_empty_install(void)
{
    fixture test;
    start(&test);

    response reply = begin(&test, 0);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    begin(&test, 4);
    reply = begin(&test, 4);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));

    CHECK(test.fake.begins == 1);
}

static void abandons_an_install_that_receives_too_much(void)
{
    fixture test;
    start(&test);
    begin(&test, 4);

    response reply = chunk(&test, "12345");

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(test.fake.aborts == 1 && test.fake.written_size == 0);
    CHECK(!test.agent.install.active);
}

static void abandons_an_install_finished_too_early(void)
{
    fixture test;
    start(&test);
    begin(&test, 8);
    chunk(&test, "1234");

    response reply = finish(&test);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(test.fake.aborts == 1 && test.fake.finishes == 0);
}

static void reports_platform_failures_with_their_result(void)
{
    fixture test;
    start(&test);

    test.fake.begin_result = PLATFORM_FAILURE;
    response reply = begin(&test, 4);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(!test.agent.install.active);

    test.fake.begin_result = RC3DS_PLATFORM_OK;
    test.fake.write_result = PLATFORM_FAILURE;
    begin(&test, 4);
    reply = chunk(&test, "1234");
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(test.fake.aborts == 1 && !test.agent.install.active);

    test.fake.write_result = RC3DS_PLATFORM_OK;
    test.fake.finish_result = PLATFORM_FAILURE;
    begin(&test, 4);
    chunk(&test, "1234");
    reply = finish(&test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(test.fake.aborts == 2 && !test.agent.install.active);

    test.fake.info_result = PLATFORM_FAILURE;
    reply = call(&test, &RC3DS_DEVICE_INFO_REQUEST_LAYOUT, NULL);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
}

static void abort_cancels_a_running_install_and_is_harmless_otherwise(void)
{
    fixture test;
    start(&test);

    response reply = call(&test, &RC3DS_INSTALL_ABORT_REQUEST_LAYOUT, NULL);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_INSTALL_ABORT));
    CHECK(test.fake.aborts == 0);

    begin(&test, 4);
    reply = call(&test, &RC3DS_INSTALL_ABORT_REQUEST_LAYOUT, NULL);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_INSTALL_ABORT));
    CHECK(test.fake.aborts == 1 && !test.agent.install.active);
}

static void a_dropped_connection_abandons_the_install(void)
{
    fixture test;
    start(&test);
    begin(&test, 4);

    rc3ds_agent_connection_closed(&test.agent);
    rc3ds_agent_connection_closed(&test.agent);

    CHECK(test.fake.aborts == 1 && !test.agent.install.active);
}

static void launches_and_deletes_titles(void)
{
    fixture test;
    rc3ds_title_launch_request launch = {.title_id = TITLE_ID};
    rc3ds_title_delete_request deletion = {.title_id = TITLE_ID + 1};
    start(&test);

    response reply = call(&test, &RC3DS_TITLE_LAUNCH_REQUEST_LAYOUT, &launch);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_TITLE_LAUNCH));
    reply = call(&test, &RC3DS_TITLE_DELETE_REQUEST_LAYOUT, &deletion);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_TITLE_DELETE));

    CHECK(test.fake.launched == TITLE_ID && test.fake.deleted == TITLE_ID + 1);

    launch.paused = 1;
    reply = call(&test, &RC3DS_TITLE_LAUNCH_REQUEST_LAYOUT, &launch);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_TITLE_LAUNCH) &&
          test.fake.launched_flags == RC3DS_LAUNCH_PAUSED);

    test.fake.title_result = PLATFORM_FAILURE;
    reply = call(&test, &RC3DS_TITLE_LAUNCH_REQUEST_LAYOUT, &launch);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    reply = call(&test, &RC3DS_TITLE_DELETE_REQUEST_LAYOUT, &deletion);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
}

static void refuses_to_launch_during_an_install(void)
{
    fixture test;
    rc3ds_title_launch_request launch = {.title_id = TITLE_ID};
    start(&test);
    begin(&test, 4);

    response reply = call(&test, &RC3DS_TITLE_LAUNCH_REQUEST_LAYOUT, &launch);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(test.fake.launched == 0);
}

static void serves_files_and_abandons_a_file_write_on_close(void)
{
    fixture test;
    rc3ds_file_write_begin_request request = {.path = {(const uint8_t *)"/f", 2}, .size = 4};
    start(&test);

    response reply = call(&test, &RC3DS_FILE_WRITE_BEGIN_REQUEST_LAYOUT, &request);
    rc3ds_agent_connection_closed(&test.agent);

    CHECK(is_empty_reply(&reply, RC3DS_TYPE_FILE_WRITE_BEGIN));
    CHECK(test.fake.file_writes_begun == 1 && test.fake.file_writes_abandoned == 1);
}

static void takes_a_screenshot_of_its_own_screens(void)
{
    fixture test;
    rc3ds_screenshot_response layout = {0};
    rc3ds_screenshot_read_response bytes = {0};
    start(&test);

    rc3ds_screenshot_request take = {.encoding = RC3DS_SCREENSHOT_ENCODING_RAW};
    response reply = call(&test, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &take);
    CHECK(reply.header.type == RC3DS_TYPE_SCREENSHOT);
    CHECK(rc3ds_message_decode(&RC3DS_SCREENSHOT_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &layout) == RC3DS_MESSAGE_OK);
    CHECK(layout.size == SCREEN_BYTES && layout.top_width == 2);

    rc3ds_screenshot_read_request read = {.offset = 3, .length = 4};
    reply = call(&test, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &read);
    CHECK(reply.header.type == RC3DS_TYPE_SCREENSHOT_READ);
    CHECK(rc3ds_message_decode(&RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &bytes) == RC3DS_MESSAGE_OK);
    const uint8_t expected[] = {0xA3, 0xA4, 0xA5, 0xA6};
    CHECK(bytes.data.length == 4 && memcmp(bytes.data.data, expected, 4) == 0);
}

int main(void)
{
    RUN(reports_the_device_state);
    RUN(installs_a_title_sent_in_chunks);
    RUN(installing_itself_launches_the_new_build_once_replied);
    RUN(says_so_when_the_new_build_cannot_be_launched);
    RUN(a_failed_install_of_itself_launches_nothing);
    RUN(refuses_chunks_and_finish_without_a_begin);
    RUN(refuses_a_second_begin_and_an_empty_install);
    RUN(abandons_an_install_that_receives_too_much);
    RUN(abandons_an_install_finished_too_early);
    RUN(reports_platform_failures_with_their_result);
    RUN(abort_cancels_a_running_install_and_is_harmless_otherwise);
    RUN(a_dropped_connection_abandons_the_install);
    RUN(launches_and_deletes_titles);
    RUN(refuses_to_launch_during_an_install);
    RUN(serves_files_and_abandons_a_file_write_on_close);
    RUN(takes_a_screenshot_of_its_own_screens);
    return check_failures == 0 ? 0 : 1;
}
