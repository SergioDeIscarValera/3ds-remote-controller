#include "rc3ds/probe.h"

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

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

static void handle_screenshot(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    const rc3ds_screen_source *screens = &probe->config.screens;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, NULL))
        return;
    probe->has_screenshot = false;
    uint32_t result = screens->capture(screens->context, &probe->screenshot);
    if (result != 0) {
        rc3ds_request_fail_platform(request, result, "could not read the screens");
        return;
    }
    probe->has_screenshot = true;
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &probe->screenshot.layout);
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
    uint32_t size = probe->screenshot.layout.size;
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
        .data = {probe->screenshot.pixels + read.offset, length},
    };
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, &response);
}

void rc3ds_probe_init(rc3ds_probe *probe, const rc3ds_probe_config *config)
{
    atomic_init(&probe->stop_requested, false);
    probe->config = *config;
    probe->has_screenshot = false;
    probe->routes[0] = (rc3ds_route){RC3DS_TYPE_PROBE_STOP, handle_stop, probe};
    probe->routes[1] = (rc3ds_route){RC3DS_TYPE_LOG_READ, handle_log_read, probe};
    probe->routes[2] = (rc3ds_route){RC3DS_TYPE_SCREENSHOT, handle_screenshot, probe};
    probe->routes[3] = (rc3ds_route){RC3DS_TYPE_SCREENSHOT_READ, handle_screenshot_read, probe};
}

bool rc3ds_probe_stop_requested(rc3ds_probe *probe)
{
    return atomic_load(&probe->stop_requested);
}
