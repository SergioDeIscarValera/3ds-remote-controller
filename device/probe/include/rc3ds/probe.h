#ifndef RC3DS_PROBE_H
#define RC3DS_PROBE_H

#include "rc3ds/burst.h"
#include "rc3ds/crash.h"
#include "rc3ds/file_service.h"
#include "rc3ds/input.h"
#include "rc3ds/live.h"
#include "rc3ds/log.h"
#include "rc3ds/metrics.h"
#include "rc3ds/pacer.h"
#include "rc3ds/profile.h"
#include "rc3ds/recording.h"
#include "rc3ds/screens.h"
#include "rc3ds/screenshot_service.h"
#include "rc3ds/server.h"
#include "rc3ds/state.h"
#include "rc3ds/stops.h"

#include <stdatomic.h>
#include <stdbool.h>

#define RC3DS_PROBE_ROUTE_COUNT                                                                    \
    (14 + RC3DS_LIVE_ROUTE_COUNT + RC3DS_RECORDING_ROUTE_COUNT + RC3DS_PROFILE_ROUTE_COUNT +       \
     RC3DS_STOPS_ROUTE_COUNT + RC3DS_BURST_ROUTE_COUNT + RC3DS_FILE_ROUTE_COUNT)

/* Reads the game's memory now, from the host's thread. */
typedef struct {
    void (*read)(void *context, rc3ds_memory_status_response *out);
    void *context;
} rc3ds_memory_source;

typedef struct {
    rc3ds_log *log;
    rc3ds_screen_source screens;
    rc3ds_input *input;
    const rc3ds_crash *crash;
    rc3ds_metrics *metrics;
    rc3ds_memory_source memory;
    rc3ds_state *state;
    rc3ds_pacer *pacer;
    rc3ds_live_port live;
    rc3ds_recording_port recording;
    rc3ds_profile_port profile;
    rc3ds_stops_port stops;
    rc3ds_burst_port burst;
    const rc3ds_file_system *files;
} rc3ds_probe_config;

/* What a game that links the probe serves, apart from hello and ping. Requests
   are served on the probe's own thread; the game's thread reads the flags. */
typedef struct {
    atomic_bool stop_requested;
    rc3ds_probe_config config;
    rc3ds_screenshot_service screenshots;
    rc3ds_live live;
    rc3ds_recording recording;
    rc3ds_profile profile;
    rc3ds_stops_service stops;
    rc3ds_burst burst;
    rc3ds_file_service files;
    uint8_t text[RC3DS_LOG_CAPACITY];
    rc3ds_state_copy state;
    rc3ds_route routes[RC3DS_PROBE_ROUTE_COUNT];
} rc3ds_probe;

/* Everything the configuration points to must outlive the probe. */
void rc3ds_probe_init(rc3ds_probe *probe, const rc3ds_probe_config *config);

bool rc3ds_probe_stop_requested(rc3ds_probe *probe);

/* Answers what waited for the game. Call it now and then, from the thread that serves. */
void rc3ds_probe_tend(rc3ds_probe *probe);

/* Answers all that was put off, and abandons a file left half written: the host leaves. */
void rc3ds_probe_host_leaves(rc3ds_probe *probe);

#endif
