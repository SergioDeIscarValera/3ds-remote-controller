#ifndef RC3DS_RECORDING_H
#define RC3DS_RECORDING_H

#include "rc3ds/live.h"
#include "rc3ds/messages.h"
#include "rc3ds/recorder.h"
#include "rc3ds/server.h"

#include <stdint.h>

#define RC3DS_RECORDING_ROUTE_COUNT 5
#define RC3DS_ADDRESS_RANGE_SIZE 8u

typedef enum {
    RC3DS_RECORDING_DONE,
    RC3DS_RECORDING_NO_ROOM,      /* a moment of the game does not fit in the room it gets */
    RC3DS_RECORDING_NO_FRAME,     /* the game did not reach its main loop in time */
    RC3DS_RECORDING_NOT_THERE,    /* the frame is not recorded */
    RC3DS_RECORDING_CANNOT_LEAVE, /* the crash was not on the game's main thread */
} rc3ds_recording_result;

/* except holds except_count address_range records and stays in the game's memory. */
typedef struct {
    const uint8_t *except;
    uint32_t except_count;
    uint32_t interval;
    uint32_t room;
} rc3ds_recording_order;

/* The recorder of a game, as its platform runs it. Every call comes from the thread that
   serves the host. */
typedef struct {
    void *context;
    rc3ds_recording_result (*start)(void *context, const rc3ds_recording_order *order,
                                    uint32_t *room);
    rc3ds_recording_result (*stop)(void *context);
    /* Keeps the moment in which the game's frame starts. */
    rc3ds_recording_result (*keep)(void *context);
    rc3ds_recording_result (*go)(void *context, const rc3ds_replay *wanted, uint32_t *moment);
    rc3ds_recording_status_response (*status)(void *context);
    /* What the host does next is no replay. */
    void (*take_over)(void *context);
} rc3ds_recording_port;

/* Serves the operations that record a game and take it back. */
typedef struct {
    rc3ds_recording_port port;
    const rc3ds_live *live;
} rc3ds_recording;

/* live finds what the host left in the game's memory. */
void rc3ds_recording_init(rc3ds_recording *recording, const rc3ds_recording_port *port,
                          const rc3ds_live *live);

/* Fills RC3DS_RECORDING_ROUTE_COUNT routes. */
void rc3ds_recording_routes(rc3ds_recording *recording, rc3ds_route *routes);

/* The range at index of a list of address_range records. */
rc3ds_address_range rc3ds_recording_range_at(const uint8_t *ranges, uint32_t index);

#endif
