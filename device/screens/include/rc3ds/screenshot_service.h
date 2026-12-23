#ifndef RC3DS_SCREENSHOT_SERVICE_H
#define RC3DS_SCREENSHOT_SERVICE_H

#include "rc3ds/screen_encoder.h"
#include "rc3ds/screen_stripes.h"
#include "rc3ds/screens.h"
#include "rc3ds/server.h"

#include <stdbool.h>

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
} rc3ds_screenshot_service;

void rc3ds_screenshot_service_init(rc3ds_screenshot_service *service, rc3ds_screen_source source);

/* Route handlers; their context is the service. */
void rc3ds_screenshot_service_take(void *service, const rc3ds_request *request);
void rc3ds_screenshot_service_take_changes(void *service, const rc3ds_request *request);
void rc3ds_screenshot_service_read(void *service, const rc3ds_request *request);

#endif
