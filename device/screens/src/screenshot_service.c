#include "rc3ds/screenshot_service.h"

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

void rc3ds_screenshot_service_init(rc3ds_screenshot_service *service, rc3ds_screen_source source)
{
    service->source = source;
    service->has_screenshot = false;
    rc3ds_screen_encoder_init(&service->encoder, source.allocate);
}

static bool is_known_encoding(uint8_t encoding)
{
    return encoding == RC3DS_SCREENSHOT_ENCODING_RAW ||
           encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA;
}

void rc3ds_screenshot_service_take(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    const rc3ds_screen_source *screens = &service->source;
    rc3ds_screenshot_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &wanted))
        return;
    if (!is_known_encoding(wanted.encoding)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "unknown encoding");
        return;
    }
    service->has_screenshot = false;
    uint32_t result = screens->capture(screens->context, &service->taken);
    if (result != 0) {
        rc3ds_request_fail_platform(request, result, "could not read the screens");
        return;
    }
    rc3ds_screenshot_response layout = service->taken.layout;
    service->served = (rc3ds_span){service->taken.pixels, layout.size};
    if (wanted.encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA &&
        !rc3ds_screen_encode(&service->encoder, &service->taken, &service->served)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "not enough memory to encode the screenshot");
        return;
    }
    service->has_screenshot = true;
    layout.encoding = wanted.encoding;
    layout.size = service->served.length;
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &layout);
}

void rc3ds_screenshot_service_read(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    rc3ds_screenshot_read_request read;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &read))
        return;
    if (!service->has_screenshot) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no screenshot was taken");
        return;
    }
    uint32_t size = service->served.length;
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
        .data = {service->served.data + read.offset, length},
    };
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, &response);
}
