#ifndef RC3DS_STOPS_H
#define RC3DS_STOPS_H

#include "rc3ds/live.h"
#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_STOPS_ROUTE_COUNT 3
#define RC3DS_STOPS_MOST 256u
#define RC3DS_STOP_LEG_SIZE 8u
#define RC3DS_STOPS_MOST_WAIT_MS 100u
#define RC3DS_STOPS_MOST_RANGES 8u
#define RC3DS_STOPS_MOST_WATCHED 256u

/* The game came by a place, for so many times since the frame started. Places are numbered
   from 1, and place 0 is none. */
typedef struct {
    uint32_t place;
    uint32_t frame;
    uint32_t passes;
} rc3ds_stop_pass;

typedef struct {
    const uint8_t *start;
    uint32_t size;
} rc3ds_stops_range;

/* The game stops at the end of a path of legs stop_leg records, which stays in its memory.
   Without a path it stops at the first of the places 1 to wanted, or where what it watches
   has changed, if stops_at_wanted is set. */
typedef struct {
    const uint8_t *path;
    uint32_t legs;
    uint32_t wanted;
    bool stops_at_wanted;
    uint32_t range_count;
    rc3ds_stops_range ranges[RC3DS_STOPS_MOST_RANGES];
} rc3ds_stops_order;

/* Where the game stops. Only its main thread comes by places, and the order changes while
   that thread waits. before is the last pass by a place that is wanted, or the last by any
   before a change was seen; changed is the range that changed, from 1. */
typedef struct {
    rc3ds_stops_order order;
    rc3ds_stop_leg leg;
    uint32_t legs_done;
    uint32_t frame;
    uint32_t passes[RC3DS_STOPS_MOST + 1];
    rc3ds_stop_pass here;
    rc3ds_stop_pass before;
    rc3ds_stop_pass last;
    uint32_t changed;
    uint8_t seen[RC3DS_STOPS_MOST_WATCHED];
} rc3ds_stops;

/* Counts from now on, in the frame that the game is in. */
void rc3ds_stops_set(rc3ds_stops *stops, const rc3ds_stops_order *order);

/* A frame starts. True when the game is to be held there: what it watches has changed. */
bool rc3ds_stops_frame(rc3ds_stops *stops, uint32_t frame);

/* The game comes by a place. True when it is where it stops, which here then tells. */
bool rc3ds_stops_pass(rc3ds_stops *stops, uint32_t place);

typedef enum {
    RC3DS_STOPS_DONE,
    RC3DS_STOPS_BUSY, /* the game is neither held nor stopped */
    RC3DS_STOPS_NOT_STOPPED,
    RC3DS_STOPS_NO_CODE, /* the game is one that runs no code of its own */
} rc3ds_stops_result;

/* Stops the game, as its platform does it. Every call comes from the thread that serves the
   host. */
typedef struct {
    void *context;
    /* A game that runs only takes an order that asks for nothing. */
    rc3ds_stops_result (*set)(void *context, const rc3ds_stops_order *order,
                              rc3ds_stops_set_response *response);
    /* Gives a game that runs up to wait_ms to stop. */
    rc3ds_stops_status_response (*status)(void *context, uint32_t wait_ms);
    rc3ds_stops_result (*go_on)(void *context);
} rc3ds_stops_port;

typedef struct {
    rc3ds_stops_port port;
    const rc3ds_live *live;
} rc3ds_stops_service;

/* live finds the path that the host left in the game's memory. */
void rc3ds_stops_init(rc3ds_stops_service *service, const rc3ds_stops_port *port,
                      const rc3ds_live *live);

/* Fills RC3DS_STOPS_ROUTE_COUNT routes, which use service from then on. */
void rc3ds_stops_routes(rc3ds_stops_service *service, rc3ds_route *routes);

#endif
