#ifndef RC3DS_PROFILE_H
#define RC3DS_PROFILE_H

#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdint.h>

#define RC3DS_PROFILE_ROUTE_COUNT 2

typedef enum {
    RC3DS_PROFILE_DONE,
    RC3DS_PROFILE_NO_ROOM,  /* the game's heap leaves no room for the events */
    RC3DS_PROFILE_NO_FRAME, /* the game did not reach its main loop in time */
} rc3ds_profile_result;

/* The trace of a game, as its platform takes it. Every call comes from the thread that
   serves the host. */
typedef struct {
    void *context;
    rc3ds_profile_result (*start)(void *context, uint32_t room,
                                  rc3ds_profile_start_response *started);
    rc3ds_profile_result (*stop)(void *context, rc3ds_profile_stop_response *stopped);
} rc3ds_profile_port;

/* Fills RC3DS_PROFILE_ROUTE_COUNT routes, which use port from then on. */
void rc3ds_profile_routes(rc3ds_profile_port *port, rc3ds_route *routes);

#endif
