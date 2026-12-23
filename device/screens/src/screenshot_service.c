#include "rc3ds/screenshot_service.h"

/* What a reply to screen_changes has room for beside its other fields. */
#define FIRST_CHUNK_SIZE (RC3DS_FRAME_MAX_PAYLOAD - 64u)

/* What a look at the screens is for, and what came of it. */
typedef struct {
    rc3ds_screenshot_service *service;
    bool only_changes;
    uint32_t since;
    rc3ds_screens shown;
    rc3ds_picture picture;
    rc3ds_changed_stripes changed;
    const char *trouble;
} screens_look;

void rc3ds_screenshot_service_init(rc3ds_screenshot_service *service, rc3ds_screen_source source)
{
    *service = (rc3ds_screenshot_service){.source = source};
    rc3ds_screen_encoder_init(&service->encoder, source.allocate);
}

static bool reserve(rc3ds_screenshot_service *service, size_t size)
{
    if (size <= service->capacity)
        return true;
    uint8_t *larger = service->source.allocate(size);
    if (larger == NULL)
        return false;
    service->pixels = larger;
    service->capacity = size;
    return true;
}

static void look_at(void *context, const rc3ds_screens *shown)
{
    screens_look *seen = context;
    rc3ds_screenshot_service *service = seen->service;
    uint32_t top_size = rc3ds_screen_size(&shown->top);
    uint32_t bottom_size = rc3ds_screen_size(&shown->bottom);

    seen->shown = *shown;
    if (top_size == 0 || bottom_size == 0 ||
        shown->top.width + shown->bottom.width > RC3DS_WIDEST_SCREENS) {
        seen->trouble = "the screens are of a kind that is not known";
        return;
    }
    if (!reserve(service, top_size + bottom_size)) {
        seen->trouble = "not enough memory to copy the screens";
        return;
    }
    seen->picture = (rc3ds_picture){
        .pixels = service->pixels,
        .top_size = top_size,
        .bottom_size = bottom_size,
        .top_format = shown->top.format,
        .bottom_format = shown->bottom.format,
    };
    if (seen->only_changes) {
        rc3ds_screen_stripes_take(&service->stripes, shown, seen->since, service->pixels,
                                  &seen->changed);
        seen->picture.top_size = seen->changed.top_size;
        seen->picture.bottom_size = seen->changed.bottom_size;
        return;
    }
    rc3ds_screen_copy(rc3ds_screen_copy(service->pixels, &shown->top), &shown->bottom);
}

/* Returns false once it answered that it could not. */
static bool see_the_screens(screens_look *seen, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = seen->service;
    service->has_screenshot = false;
    uint32_t result = service->source.show(service->source.context, look_at, seen);
    if (result != 0) {
        rc3ds_request_fail_platform(request, result, "could not read the screens");
        return false;
    }
    if (seen->trouble != NULL) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED, seen->trouble);
        return false;
    }
    service->served =
        (rc3ds_span){service->pixels, seen->picture.top_size + seen->picture.bottom_size};
    return true;
}

static bool encode(screens_look *seen, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = seen->service;
    if (rc3ds_screen_encode(&service->encoder, &seen->picture, &service->served))
        return true;
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                       "not enough memory to encode the screenshot");
    return false;
}

void rc3ds_screenshot_service_take(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    screens_look seen = {.service = service};
    rc3ds_screenshot_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &wanted))
        return;
    bool encoded = wanted.encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA;
    if (!encoded && wanted.encoding != RC3DS_SCREENSHOT_ENCODING_RAW) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "unknown encoding");
        return;
    }
    if (!see_the_screens(&seen, request) || (encoded && !encode(&seen, request)))
        return;
    service->has_screenshot = true;
    rc3ds_screenshot_response response = {
        .top_format = seen.shown.top.format,
        .top_width = seen.shown.top.width,
        .bottom_format = seen.shown.bottom.format,
        .bottom_width = seen.shown.bottom.width,
        .height = seen.shown.top.height,
        .encoding = wanted.encoding,
        .size = service->served.length,
        .between_frames = seen.shown.between_frames,
    };
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &response);
}

/* The bytes of what is served from offset on, at most as many as a reply has room for. */
static rc3ds_span served_from(const rc3ds_screenshot_service *service, uint32_t offset,
                              uint32_t most)
{
    uint32_t left = service->served.length - offset;
    return (rc3ds_span){service->served.data + offset, left < most ? left : most};
}

void rc3ds_screenshot_service_take_changes(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    rc3ds_screen_changes_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREEN_CHANGES_REQUEST_LAYOUT, &wanted))
        return;
    screens_look seen = {.service = service, .only_changes = true, .since = wanted.since};
    if (!see_the_screens(&seen, request) || !encode(&seen, request))
        return;
    service->has_screenshot = true;
    rc3ds_screen_changes_response response = {
        .picture = service->stripes.picture,
        .top_format = seen.shown.top.format,
        .top_width = seen.shown.top.width,
        .bottom_format = seen.shown.bottom.format,
        .bottom_width = seen.shown.bottom.width,
        .height = seen.shown.top.height,
        .between_frames = seen.shown.between_frames,
        .stripes = {seen.changed.mask, seen.changed.mask_size},
        .size = service->served.length,
        .data = served_from(service, 0, FIRST_CHUNK_SIZE),
    };
    rc3ds_request_reply(request, &RC3DS_SCREEN_CHANGES_RESPONSE_LAYOUT, &response);
}

void rc3ds_screenshot_service_read(void *context, const rc3ds_request *request)
{
    const rc3ds_screenshot_service *service = context;
    rc3ds_screenshot_read_request read;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &read))
        return;
    if (!service->has_screenshot) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no screenshot was taken");
        return;
    }
    if (read.offset > service->served.length) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the offset is past the end of the screenshot");
        return;
    }
    uint32_t most = read.length < RC3DS_FRAME_MAX_PAYLOAD ? read.length : RC3DS_FRAME_MAX_PAYLOAD;
    rc3ds_screenshot_read_response response = {.data = served_from(service, read.offset, most)};
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_READ_RESPONSE_LAYOUT, &response);
}
