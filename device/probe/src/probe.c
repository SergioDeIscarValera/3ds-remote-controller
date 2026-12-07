#include "rc3ds/probe.h"

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

#include <string.h>

static void handle_stop(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;

    if (!rc3ds_request_decode(request, &RC3DS_PROBE_STOP_REQUEST_LAYOUT, NULL))
        return;
    atomic_store(&probe->stop_requested, true);
    rc3ds_request_reply(request, &RC3DS_PROBE_STOP_RESPONSE_LAYOUT, NULL);
}

static void handle_log_read(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_log_read_request read;
    uint32_t start = 0;

    if (!rc3ds_request_decode(request, &RC3DS_LOG_READ_REQUEST_LAYOUT, &read))
        return;
    size_t length =
        rc3ds_log_read(probe->config.log, read.cursor, probe->text, sizeof probe->text, &start);
    rc3ds_log_read_response response = {
        .start = start,
        .next = start + (uint32_t)length,
        .text = {probe->text, (uint32_t)length},
    };
    rc3ds_request_reply(request, &RC3DS_LOG_READ_RESPONSE_LAYOUT, &response);
}

static bool is_known_encoding(uint8_t encoding)
{
    return encoding == RC3DS_SCREENSHOT_ENCODING_RAW ||
           encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA;
}

static void handle_screenshot(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    const rc3ds_screen_source *screens = &probe->config.screens;
    rc3ds_screenshot_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &wanted))
        return;
    if (!is_known_encoding(wanted.encoding)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "unknown encoding");
        return;
    }
    probe->has_screenshot = false;
    uint32_t result = screens->capture(screens->context, &probe->screenshot);
    if (result != 0) {
        rc3ds_request_fail_platform(request, result, "could not read the screens");
        return;
    }
    rc3ds_screenshot_response layout = probe->screenshot.layout;
    probe->served = (rc3ds_span){probe->screenshot.pixels, layout.size};
    if (wanted.encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA &&
        !rc3ds_screen_encode(&probe->encoder, &probe->screenshot, &probe->served)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "not enough memory to encode the screenshot");
        return;
    }
    probe->has_screenshot = true;
    layout.encoding = wanted.encoding;
    layout.size = probe->served.length;
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &layout);
}

static void handle_screenshot_read(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_screenshot_read_request read;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &read))
        return;
    if (!probe->has_screenshot) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no screenshot was taken");
        return;
    }
    uint32_t size = probe->served.length;
    if (read.offset > size) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the offset is past the end of the screenshot");
        return;
    }
    uint32_t length = size - read.offset;
    if (length > read.length)
        length = read.length;
    if (length > RC3DS_FRAME_MAX_PAYLOAD)
        length = RC3DS_FRAME_MAX_PAYLOAD;
    rc3ds_screenshot_read_response response = {
        .data = {probe->served.data + read.offset, length},
    };
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, &response);
}

_Static_assert(RC3DS_INPUT_MAX_STEPS == 512u, "the refusal below names the limit");

static void handle_input_play(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_input_play_request play;

    if (!rc3ds_request_decode(request, &RC3DS_INPUT_PLAY_REQUEST_LAYOUT, &play))
        return;
    switch (rc3ds_input_play(probe->config.input, play.steps)) {
    case RC3DS_INPUT_OK:
        rc3ds_request_reply(request, &RC3DS_INPUT_PLAY_RESPONSE_LAYOUT, NULL);
        return;
    case RC3DS_INPUT_MALFORMED:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_MALFORMED_PAYLOAD, "malformed input steps");
        return;
    case RC3DS_INPUT_TOO_MANY_STEPS:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "at most 512 input steps");
        return;
    case RC3DS_INPUT_EMPTY_STEP:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "every input step needs at least one frame");
        return;
    }
}

static void handle_input_status(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_input_status_response status;

    if (!rc3ds_request_decode(request, &RC3DS_INPUT_STATUS_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_input_progress(probe->config.input, &status.remaining_frames, &status.scans);
    rc3ds_request_reply(request, &RC3DS_INPUT_STATUS_RESPONSE_LAYOUT, &status);
}

_Static_assert(RC3DS_METRICS_FRAMES * 13u <= RC3DS_LOG_CAPACITY,
               "every kept frame fits in one reply");

static void handle_metrics_read(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_metrics_read_request read;
    uint32_t start = 0;
    size_t used = 0;

    if (!rc3ds_request_decode(request, &RC3DS_METRICS_READ_REQUEST_LAYOUT, &read))
        return;
    uint32_t count = rc3ds_metrics_read(probe->config.metrics, read.cursor, probe->frames,
                                        RC3DS_METRICS_FRAMES, &start);
    for (uint32_t index = 0; index < count; index++) {
        size_t written = 0;
        rc3ds_message_encode(&RC3DS_FRAME_SAMPLE_LAYOUT, &probe->frames[index], probe->text + used,
                             sizeof probe->text - used, &written);
        used += written;
    }
    rc3ds_metrics_read_response response = {
        .start = start,
        .next = start + count,
        .frames = {probe->text, (uint32_t)used},
    };
    rc3ds_request_reply(request, &RC3DS_METRICS_READ_RESPONSE_LAYOUT, &response);
}

static void handle_memory_status(void *context, const rc3ds_request *request)
{
    const rc3ds_probe *probe = context;
    rc3ds_memory_status_response memory = {0};

    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_STATUS_REQUEST_LAYOUT, NULL))
        return;
    probe->config.memory.read(probe->config.memory.context, &memory);
    rc3ds_request_reply(request, &RC3DS_MEMORY_STATUS_RESPONSE_LAYOUT, &memory);
}

_Static_assert(RC3DS_STATE_VALUES *
                       (2u + RC3DS_STATE_NAME_MAX + 1u + 4u + 2u + RC3DS_STATE_TEXT_MAX) <=
                   RC3DS_LOG_CAPACITY,
               "every watched value fits in one reply");

static void handle_state_read(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    const rc3ds_state_copy *copy = &probe->state;
    size_t used = 0;

    if (!rc3ds_request_decode(request, &RC3DS_STATE_READ_REQUEST_LAYOUT, NULL))
        return;
    if (!rc3ds_state_read(probe->config.state, &probe->state)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "the game kept its values busy; ask again");
        return;
    }
    for (uint32_t index = 0; index < copy->count; index++) {
        const char *name = rc3ds_state_name(probe->config.state, index);
        rc3ds_state_value value = {
            .name = {(const uint8_t *)name, (uint32_t)strlen(name)},
            .kind = copy->kinds[index],
            .number = copy->numbers[index],
            .text = {copy->texts[index], copy->text_lengths[index]},
        };
        size_t written = 0;
        rc3ds_message_encode(&RC3DS_STATE_VALUE_LAYOUT, &value, probe->text + used,
                             sizeof probe->text - used, &written);
        used += written;
    }
    rc3ds_state_read_response response = {
        .frame = copy->frame,
        .values = {probe->text, (uint32_t)used},
    };
    rc3ds_request_reply(request, &RC3DS_STATE_READ_RESPONSE_LAYOUT, &response);
}

static void handle_frame_control(void *context, const rc3ds_request *request)
{
    const rc3ds_probe *probe = context;
    rc3ds_pacer *pacer = probe->config.pacer;
    rc3ds_frame_control_request order;

    if (!rc3ds_request_decode(request, &RC3DS_FRAME_CONTROL_REQUEST_LAYOUT, &order))
        return;
    switch (order.action) {
    case RC3DS_FRAME_ACTION_STATUS:
        break;
    case RC3DS_FRAME_ACTION_RUN:
        rc3ds_pacer_run(pacer);
        break;
    case RC3DS_FRAME_ACTION_PAUSE:
        rc3ds_pacer_pause(pacer);
        break;
    case RC3DS_FRAME_ACTION_STEP:
        if (order.frames == 0 || order.frames == RC3DS_PACER_FREE) {
            rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                               "a step runs 1 to 4294967294 frames");
            return;
        }
        rc3ds_pacer_step(pacer, order.frames);
        break;
    default:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "unknown frame action");
        return;
    }
    rc3ds_pacer_status now = rc3ds_pacer_status_now(pacer);
    rc3ds_frame_control_response response = {
        .held = now.held ? 1 : 0,
        .frame = now.frame,
        .to_run = now.to_run,
    };
    rc3ds_request_reply(request, &RC3DS_FRAME_CONTROL_RESPONSE_LAYOUT, &response);
}

static void handle_crash_report(void *context, const rc3ds_request *request)
{
    const rc3ds_probe *probe = context;

    if (!rc3ds_request_decode(request, &RC3DS_CRASH_REPORT_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_crash_report_response report = rc3ds_crash_report(probe->config.crash);
    rc3ds_request_reply(request, &RC3DS_CRASH_REPORT_RESPONSE_LAYOUT, &report);
}

void rc3ds_probe_init(rc3ds_probe *probe, const rc3ds_probe_config *config)
{
    atomic_init(&probe->stop_requested, false);
    probe->config = *config;
    probe->has_screenshot = false;
    rc3ds_screen_encoder_init(&probe->encoder);
    probe->routes[0] = (rc3ds_route){RC3DS_TYPE_PROBE_STOP, handle_stop, probe};
    probe->routes[1] = (rc3ds_route){RC3DS_TYPE_LOG_READ, handle_log_read, probe};
    probe->routes[2] = (rc3ds_route){RC3DS_TYPE_SCREENSHOT, handle_screenshot, probe};
    probe->routes[3] = (rc3ds_route){RC3DS_TYPE_SCREENSHOT_READ, handle_screenshot_read, probe};
    probe->routes[4] = (rc3ds_route){RC3DS_TYPE_INPUT_PLAY, handle_input_play, probe};
    probe->routes[5] = (rc3ds_route){RC3DS_TYPE_INPUT_STATUS, handle_input_status, probe};
    probe->routes[6] = (rc3ds_route){RC3DS_TYPE_CRASH_REPORT, handle_crash_report, probe};
    probe->routes[7] = (rc3ds_route){RC3DS_TYPE_METRICS_READ, handle_metrics_read, probe};
    probe->routes[8] = (rc3ds_route){RC3DS_TYPE_MEMORY_STATUS, handle_memory_status, probe};
    probe->routes[9] = (rc3ds_route){RC3DS_TYPE_STATE_READ, handle_state_read, probe};
    probe->routes[10] = (rc3ds_route){RC3DS_TYPE_FRAME_CONTROL, handle_frame_control, probe};
}

bool rc3ds_probe_stop_requested(rc3ds_probe *probe)
{
    return atomic_load(&probe->stop_requested);
}
