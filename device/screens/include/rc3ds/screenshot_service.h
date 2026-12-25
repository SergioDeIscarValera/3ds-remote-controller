#ifndef RC3DS_SCREENSHOT_SERVICE_H
#define RC3DS_SCREENSHOT_SERVICE_H

#include "rc3ds/screen_encoder.h"
#include "rc3ds/screen_stripes.h"
#include "rc3ds/screens.h"
#include "rc3ds/server.h"

#include <stdbool.h>

/* What a look at the screens is for, and what came of it. */
typedef struct {
    bool only_changes;
    uint32_t since;
    rc3ds_screens shown;
    rc3ds_picture picture;
    rc3ds_changed_stripes changed;
    uint32_t platform_result;
    const char *trouble;
} rc3ds_screens_look;

/* Takes both screens when asked, or what changed on them, and serves them in chunks: the
   screenshot, screen_changes and screenshot_read requests, for any device that has screens. */
typedef struct {
    rc3ds_screen_source source;
    uint8_t *pixels;
    size_t capacity;
    rc3ds_screen_stripes stripes;
    rc3ds_screen_encoder encoder;
    rc3ds_span served;
    bool has_screenshot;
    rc3ds_screens_look look;
    /* What the picture that is made in spare time answers. */
    rc3ds_request asked;
} rc3ds_screenshot_service;

void rc3ds_screenshot_service_init(rc3ds_screenshot_service *service, rc3ds_screen_source source);

/* Route handlers; their context is the service. */
void rc3ds_screenshot_service_take(void *service, const rc3ds_request *request);
void rc3ds_screenshot_service_take_changes(void *service, const rc3ds_request *request);
void rc3ds_screenshot_service_read(void *service, const rc3ds_request *request);

/* Encodes a copy of the picture as lz4_delta and serves it as the last screenshot. Returns
   false without memory for it; otherwise *block holds it until the next picture. */
bool rc3ds_screenshot_service_serve(rc3ds_screenshot_service *service, const rc3ds_screen *picture,
                                    rc3ds_span *block);

/* Returns once no picture is in the making and all who asked for one have their answer. */
void rc3ds_screenshot_service_finish(rc3ds_screenshot_service *service);

#endif
