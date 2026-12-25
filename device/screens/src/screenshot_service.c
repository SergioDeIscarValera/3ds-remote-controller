#include "rc3ds/screenshot_service.h"

/* What a reply to screen_changes has room for beside its other fields. */
#define FIRST_CHUNK_SIZE (RC3DS_FRAME_MAX_PAYLOAD - 64u)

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
    rc3ds_screenshot_service *service = context;
    rc3ds_screens_look *look = &service->look;
    uint32_t top_size = rc3ds_screen_size(&shown->top);
    uint32_t bottom_size = rc3ds_screen_size(&shown->bottom);

    look->shown = *shown;
    if (top_size == 0 || bottom_size == 0 ||
        shown->top.width + shown->bottom.width > RC3DS_WIDEST_SCREENS) {
        look->trouble = "the screens are of a kind that is not known";
        return;
    }
    if (!reserve(service, top_size + bottom_size)) {
        look->trouble = "not enough memory to copy the screens";
        return;
    }
    look->picture = (rc3ds_picture){
        .pixels = service->pixels,
        .top_size = top_size,
        .bottom_size = bottom_size,
        .top_format = shown->top.format,
        .bottom_format = shown->bottom.format,
    };
    if (look->only_changes) {
        rc3ds_screen_stripes_take(&service->stripes, shown, look->since, service->pixels,
                                  &look->changed);
        look->picture.top_size = look->changed.top_size;
        look->picture.bottom_size = look->changed.bottom_size;
        return;
    }
    rc3ds_screen_copy(rc3ds_screen_copy(service->pixels, &shown->top), &shown->bottom);
}

typedef uint32_t (*screens_view)(void *context, rc3ds_screens_reader read, void *reader);

/* The look tells what went wrong, if anything did. */
static void make_picture(rc3ds_screenshot_service *service, screens_view view, bool encoded)
{
    rc3ds_screens_look *look = &service->look;
    look->platform_result = view(service->source.context, look_at, service);
    if (look->platform_result != 0 || look->trouble != NULL)
        return;
    service->served =
        (rc3ds_span){service->pixels, look->picture.top_size + look->picture.bottom_size};
    if (encoded && !rc3ds_screen_encode(&service->encoder, &look->picture, &service->served))
        look->trouble = "not enough memory to encode the screenshot";
}

/* Returns false once it answered that there is none. */
static bool has_picture(rc3ds_screenshot_service *service, const rc3ds_request *request)
{
    const rc3ds_screens_look *look = &service->look;
    service->has_screenshot = look->platform_result == 0 && look->trouble == NULL;
    if (look->platform_result != 0)
        rc3ds_request_fail_platform(request, look->platform_result, "could not read the screens");
    else if (look->trouble != NULL)
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED, look->trouble);
    return service->has_screenshot;
}

/* The bytes of what is served from offset on, at most as many as a reply has room for. */
static rc3ds_span served_from(const rc3ds_screenshot_service *service, uint32_t offset,
                              uint32_t most)
{
    uint32_t left = service->served.length - offset;
    return (rc3ds_span){service->served.data + offset, left < most ? left : most};
}

static void answer_with_changes(rc3ds_screenshot_service *service, const rc3ds_request *request)
{
    const rc3ds_screens_look *look = &service->look;
    if (!has_picture(service, request))
        return;
    rc3ds_screen_changes_response response = {
        .picture = service->stripes.picture,
        .top_format = look->shown.top.format,
        .top_width = look->shown.top.width,
        .bottom_format = look->shown.bottom.format,
        .bottom_width = look->shown.bottom.width,
        .height = look->shown.top.height,
        .between_frames = look->shown.between_frames,
        .stripes = {look->changed.mask, look->changed.mask_size},
        .size = service->served.length,
        .data = served_from(service, 0, FIRST_CHUNK_SIZE),
    };
    rc3ds_request_reply(request, &RC3DS_SCREEN_CHANGES_RESPONSE_LAYOUT, &response);
}

static void make_changes_at_leisure(void *context)
{
    rc3ds_screenshot_service *service = context;
    make_picture(service, service->source.glance, true);
    answer_with_changes(service, &service->asked);
}

void rc3ds_screenshot_service_finish(rc3ds_screenshot_service *service)
{
    if (service->source.spare != NULL)
        service->source.spare->finish();
}

void rc3ds_screenshot_service_take(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    rc3ds_screenshot_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_REQUEST_LAYOUT, &wanted))
        return;
    bool encoded = wanted.encoding == RC3DS_SCREENSHOT_ENCODING_LZ4_DELTA;
    if (!encoded && wanted.encoding != RC3DS_SCREENSHOT_ENCODING_RAW) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "unknown encoding");
        return;
    }
    rc3ds_screenshot_service_finish(service);
    service->look = (rc3ds_screens_look){0};
    make_picture(service, service->source.show, encoded);
    if (!has_picture(service, request))
        return;
    const rc3ds_screens *shown = &service->look.shown;
    rc3ds_screenshot_response response = {
        .top_format = shown->top.format,
        .top_width = shown->top.width,
        .bottom_format = shown->bottom.format,
        .bottom_width = shown->bottom.width,
        .height = shown->top.height,
        .encoding = wanted.encoding,
        .size = service->served.length,
        .between_frames = shown->between_frames,
    };
    rc3ds_request_reply(request, &RC3DS_SCREENSHOT_RESPONSE_LAYOUT, &response);
}

void rc3ds_screenshot_service_take_changes(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    rc3ds_screen_changes_request wanted;

    if (!rc3ds_request_decode(request, &RC3DS_SCREEN_CHANGES_REQUEST_LAYOUT, &wanted))
        return;
    rc3ds_screenshot_service_finish(service);
    service->look = (rc3ds_screens_look){.only_changes = true, .since = wanted.since};
    if (wanted.at_leisure && service->source.spare != NULL) {
        service->asked = *request;
        service->source.spare->begin(make_changes_at_leisure, service);
        return;
    }
    make_picture(service, service->source.show, true);
    answer_with_changes(service, request);
}

bool rc3ds_screenshot_service_serve(rc3ds_screenshot_service *service, const rc3ds_screen *picture,
                                    rc3ds_span *block)
{
    uint32_t size = rc3ds_screen_size(picture);

    rc3ds_screenshot_service_finish(service);
    service->has_screenshot = false;
    if (!reserve(service, size))
        return false;
    rc3ds_screen_copy(service->pixels, picture);
    rc3ds_picture alone = {
        .pixels = service->pixels, .top_size = size, .top_format = picture->format};
    if (!rc3ds_screen_encode(&service->encoder, &alone, &service->served))
        return false;
    service->has_screenshot = true;
    *block = service->served;
    return true;
}

void rc3ds_screenshot_service_read(void *context, const rc3ds_request *request)
{
    rc3ds_screenshot_service *service = context;
    rc3ds_screenshot_read_request read;

    if (!rc3ds_request_decode(request, &RC3DS_SCREENSHOT_READ_REQUEST_LAYOUT, &read))
        return;
    rc3ds_screenshot_service_finish(service);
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
