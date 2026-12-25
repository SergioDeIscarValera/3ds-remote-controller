#include "rc3ds/probe.h"

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

#include <string.h>

#define FRAMES_AT_ONCE 32u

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

_Static_assert(RC3DS_INPUT_MAX_STEPS == 512u, "the refusal below names the limit");

/* A host that plays the game itself ends its replay. */
static void take_over(const rc3ds_probe *probe)
{
    const rc3ds_recording_port *port = &probe->config.recording;
    port->take_over(port->context);
}

static void handle_input_play(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_input_play_request play;

    if (!rc3ds_request_decode(request, &RC3DS_INPUT_PLAY_REQUEST_LAYOUT, &play))
        return;
    switch (rc3ds_input_play(probe->config.input, play.steps)) {
    case RC3DS_INPUT_OK:
        take_over(probe);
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

_Static_assert(RC3DS_METRICS_FRAMES * 15u <= RC3DS_LOG_CAPACITY,
               "every kept frame fits in one reply");

typedef size_t (*frame_encoder)(const rc3ds_paced_frame *frame, uint8_t *out, size_t capacity);

static size_t encode_paced_frame(const rc3ds_paced_frame *frame, uint8_t *out, size_t capacity)
{
    size_t written = 0;
    rc3ds_message_encode(&RC3DS_PACED_FRAME_LAYOUT, frame, out, capacity, &written);
    return written;
}

static size_t encode_frame_sample(const rc3ds_paced_frame *frame, uint8_t *out, size_t capacity)
{
    const rc3ds_frame_sample sample = {frame->frame_us, frame->cpu_us, frame->gpu_us, frame->held};
    size_t written = 0;
    rc3ds_message_encode(&RC3DS_FRAME_SAMPLE_LAYOUT, &sample, out, capacity, &written);
    return written;
}

/* A few at a time, so they need no room of their own. When the game overwrites frames that
   come next, those before them are let go: the reply tells of frames in a row. */
static rc3ds_frames_read_response read_frames(rc3ds_probe *probe, uint32_t cursor,
                                              frame_encoder encode)
{
    rc3ds_paced_frame some[FRAMES_AT_ONCE];
    rc3ds_frames_read_response read = {.frames = {probe->text, 0}};
    uint32_t start = 0;
    uint32_t count =
        rc3ds_metrics_read(probe->config.metrics, cursor, some, FRAMES_AT_ONCE, &start);

    read.start = read.next = start;
    while (count > 0 && read.next - read.start + count <= RC3DS_METRICS_FRAMES) {
        if (start != read.next) {
            read.start = start;
            read.frames.length = 0;
        }
        for (uint32_t index = 0; index < count; index++)
            read.frames.length += (uint32_t)encode(&some[index], probe->text + read.frames.length,
                                                   sizeof probe->text - read.frames.length);
        read.next = start + count;
        count = rc3ds_metrics_read(probe->config.metrics, read.next, some, FRAMES_AT_ONCE, &start);
    }
    return read;
}

static void handle_frames_read(void *context, const rc3ds_request *request)
{
    rc3ds_frames_read_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_FRAMES_READ_REQUEST_LAYOUT, &wanted))
        return;
    rc3ds_frames_read_response read = read_frames(context, wanted.cursor, encode_paced_frame);
    rc3ds_request_reply(request, &RC3DS_FRAMES_READ_RESPONSE_LAYOUT, &read);
}

/* For hosts that do not know frames_read. */
static void handle_metrics_read(void *context, const rc3ds_request *request)
{
    rc3ds_metrics_read_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_METRICS_READ_REQUEST_LAYOUT, &wanted))
        return;
    rc3ds_frames_read_response read = read_frames(context, wanted.cursor, encode_frame_sample);
    rc3ds_metrics_read_response response = {read.start, read.next, read.frames};
    rc3ds_request_reply(request, &RC3DS_METRICS_READ_RESPONSE_LAYOUT, &response);
}

static void handle_slowest_frame(void *context, const rc3ds_request *request)
{
    const rc3ds_probe *probe = context;
    rc3ds_slowest_frame_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SLOWEST_FRAME_REQUEST_LAYOUT, &wanted))
        return;
    rc3ds_slowest_frame_response slowest =
        rc3ds_metrics_slowest(probe->config.metrics, wanted.first, wanted.last);
    rc3ds_request_reply(request, &RC3DS_SLOWEST_FRAME_RESPONSE_LAYOUT, &slowest);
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
        take_over(probe);
        rc3ds_pacer_run(pacer);
        break;
    case RC3DS_FRAME_ACTION_PAUSE:
        rc3ds_pacer_pause(pacer);
        break;
    case RC3DS_FRAME_ACTION_STEP:
    case RC3DS_FRAME_ACTION_HURRY:
        if (order.frames == 0 || order.frames == RC3DS_PACER_FREE) {
            rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                               "a step runs 1 to 4294967294 frames");
            return;
        }
        if (order.action == RC3DS_FRAME_ACTION_HURRY)
            rc3ds_pacer_hurry(pacer, order.frames);
        else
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
    rc3ds_screenshot_service_init(&probe->screenshots, config->screens);
    rc3ds_live_init(&probe->live, &config->live);
    rc3ds_recording_init(&probe->recording, &config->recording, &probe->live);
    rc3ds_profile_init(&probe->profile, &config->profile, &probe->live);
    rc3ds_stops_init(&probe->stops, &config->stops, &probe->live);
    rc3ds_burst_init(&probe->burst, &config->burst, &probe->screenshots);
    rc3ds_file_service_init(&probe->files, config->files, probe->text, sizeof probe->text);
    probe->routes[0] = (rc3ds_route){RC3DS_TYPE_PROBE_STOP, handle_stop, probe};
    probe->routes[1] = (rc3ds_route){RC3DS_TYPE_LOG_READ, handle_log_read, probe};
    probe->routes[2] =
        (rc3ds_route){RC3DS_TYPE_SCREENSHOT, rc3ds_screenshot_service_take, &probe->screenshots};
    probe->routes[3] = (rc3ds_route){RC3DS_TYPE_SCREENSHOT_READ, rc3ds_screenshot_service_read,
                                     &probe->screenshots};
    probe->routes[4] = (rc3ds_route){RC3DS_TYPE_INPUT_PLAY, handle_input_play, probe};
    probe->routes[5] = (rc3ds_route){RC3DS_TYPE_INPUT_STATUS, handle_input_status, probe};
    probe->routes[6] = (rc3ds_route){RC3DS_TYPE_CRASH_REPORT, handle_crash_report, probe};
    probe->routes[7] = (rc3ds_route){RC3DS_TYPE_METRICS_READ, handle_metrics_read, probe};
    probe->routes[8] = (rc3ds_route){RC3DS_TYPE_MEMORY_STATUS, handle_memory_status, probe};
    probe->routes[9] = (rc3ds_route){RC3DS_TYPE_STATE_READ, handle_state_read, probe};
    probe->routes[10] = (rc3ds_route){RC3DS_TYPE_FRAME_CONTROL, handle_frame_control, probe};
    probe->routes[11] = (rc3ds_route){RC3DS_TYPE_SLOWEST_FRAME, handle_slowest_frame, probe};
    probe->routes[12] = (rc3ds_route){RC3DS_TYPE_SCREEN_CHANGES,
                                      rc3ds_screenshot_service_take_changes, &probe->screenshots};
    probe->routes[13] = (rc3ds_route){RC3DS_TYPE_FRAMES_READ, handle_frames_read, probe};
    rc3ds_route *next = &probe->routes[14];
    rc3ds_live_routes(&probe->live, next);
    next += RC3DS_LIVE_ROUTE_COUNT;
    rc3ds_recording_routes(&probe->recording, next);
    next += RC3DS_RECORDING_ROUTE_COUNT;
    rc3ds_profile_routes(&probe->profile, next);
    next += RC3DS_PROFILE_ROUTE_COUNT;
    rc3ds_stops_routes(&probe->stops, next);
    next += RC3DS_STOPS_ROUTE_COUNT;
    rc3ds_burst_routes(&probe->burst, next);
    next += RC3DS_BURST_ROUTE_COUNT;
    memcpy(next, probe->files.routes, sizeof probe->files.routes);
}

bool rc3ds_probe_stop_requested(rc3ds_probe *probe)
{
    return atomic_load(&probe->stop_requested);
}

void rc3ds_probe_tend(rc3ds_probe *probe)
{
    rc3ds_burst_tend(&probe->burst);
}

void rc3ds_probe_host_leaves(rc3ds_probe *probe)
{
    rc3ds_burst_abandon(&probe->burst);
    rc3ds_screenshot_service_finish(&probe->screenshots);
    rc3ds_file_service_connection_closed(&probe->files);
}
