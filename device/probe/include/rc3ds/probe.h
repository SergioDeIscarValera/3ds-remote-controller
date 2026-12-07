#ifndef RC3DS_PROBE_H
#define RC3DS_PROBE_H

#include "rc3ds/log.h"
#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdatomic.h>
#include <stdbool.h>

#define RC3DS_PROBE_ROUTE_COUNT 4

/* Both screens as the screenshot operation describes them. */
typedef struct {
    rc3ds_screenshot_response layout;
    const uint8_t *pixels;
} rc3ds_screenshot;

typedef struct {
    /* Returns zero, or the platform's own code when the screens could not be read.
       The pixels stay unchanged until the next call. */
    uint32_t (*capture)(void *context, rc3ds_screenshot *out);
    void *context;
} rc3ds_screen_source;

typedef struct {
    rc3ds_log *log;
    rc3ds_screen_source screens;
} rc3ds_probe_config;

/* What a game that links the probe serves, apart from hello and ping. Requests
   are served on the probe's own thread; the game's thread reads the flags. */
typedef struct {
    atomic_bool stop_requested;
    rc3ds_probe_config config;
    rc3ds_screenshot screenshot;
    bool has_screenshot;
    uint8_t text[RC3DS_LOG_CAPACITY];
    rc3ds_route routes[RC3DS_PROBE_ROUTE_COUNT];
} rc3ds_probe;

/* The log and the screen source must outlive the probe. */
void rc3ds_probe_init(rc3ds_probe *probe, const rc3ds_probe_config *config);

bool rc3ds_probe_stop_requested(rc3ds_probe *probe);

#endif
