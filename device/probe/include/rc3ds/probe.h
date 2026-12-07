#ifndef RC3DS_PROBE_H
#define RC3DS_PROBE_H

#include "rc3ds/log.h"
#include "rc3ds/server.h"

#include <stdatomic.h>
#include <stdbool.h>

#define RC3DS_PROBE_ROUTE_COUNT 2

/* What a game that links the probe serves, apart from hello and ping. Requests
   are served on the probe's own thread; the game's thread reads the flags. */
typedef struct {
    atomic_bool stop_requested;
    rc3ds_log *log;
    uint8_t text[RC3DS_LOG_CAPACITY];
    rc3ds_route routes[RC3DS_PROBE_ROUTE_COUNT];
} rc3ds_probe;

/* log is the game's output; it must outlive the probe. */
void rc3ds_probe_init(rc3ds_probe *probe, rc3ds_log *log);

bool rc3ds_probe_stop_requested(rc3ds_probe *probe);

#endif
