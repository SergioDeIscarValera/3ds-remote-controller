#ifndef RC3DS_PROFILE_H
#define RC3DS_PROFILE_H

#include "rc3ds/live.h"
#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdint.h>

#define RC3DS_PROFILE_ROUTE_COUNT 2

typedef enum {
    RC3DS_PROFILE_DONE,
    RC3DS_PROFILE_NO_ROOM,  /* the game's heap leaves no room for the events */
    RC3DS_PROFILE_NO_FRAME, /* the game did not reach its main loop in time */
} rc3ds_profile_result;

/* What to trace in at most room bytes, and the memory to watch meanwhile. */
typedef struct {
    uint32_t room;
    const uint8_t *watched;
    uint32_t watched_size;
} rc3ds_profile_order;

/* The trace of a game, as its platform takes it. Every call comes from the thread that
   serves the host. */
typedef struct {
    void *context;
    rc3ds_profile_result (*start)(void *context, const rc3ds_profile_order *order,
                                  rc3ds_profile_start_response *started);
    rc3ds_profile_result (*stop)(void *context, rc3ds_profile_stop_response *stopped);
} rc3ds_profile_port;

/* live tells what of the game's memory can be watched. */
typedef struct {
    rc3ds_profile_port port;
    const rc3ds_live *live;
} rc3ds_profile;

void rc3ds_profile_init(rc3ds_profile *profile, const rc3ds_profile_port *port,
                        const rc3ds_live *live);

/* Fills RC3DS_PROFILE_ROUTE_COUNT routes, which use profile from then on. */
void rc3ds_profile_routes(rc3ds_profile *profile, rc3ds_route *routes);

#endif
