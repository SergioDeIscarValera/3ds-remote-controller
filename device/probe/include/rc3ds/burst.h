#ifndef RC3DS_BURST_H
#define RC3DS_BURST_H

#include "rc3ds/messages.h"
#include "rc3ds/screenshot_service.h"
#include "rc3ds/server.h"

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_BURST_ROUTE_COUNT 2
#define RC3DS_BURST_PICTURES_MOST 64u

/* Which picture of those presented one is, and when, both counted from the first kept. */
typedef struct {
    uint32_t number;
    uint32_t us;
} rc3ds_burst_mark;

/* Decides which of the pictures that a game presents are kept. */
typedef struct {
    uint32_t wanted;
    uint32_t quiet_us;
    uint32_t heard;
    uint64_t quiet_since_us;
    uint32_t presented;
    bool began;
    uint32_t drawn_over;
    uint32_t first_number;
    uint64_t first_us;
    uint32_t kept;
    rc3ds_burst_mark marks[RC3DS_BURST_PICTURES_MOST];
} rc3ds_burst_plan;

/* heard counts what came from the network so far, here as below. */
void rc3ds_burst_plan_begin(rc3ds_burst_plan *plan, const rc3ds_burst_request *order,
                            uint32_t heard, uint64_t now_us);

/* Whether to copy the picture that the game has just presented. */
bool rc3ds_burst_plan_wants(rc3ds_burst_plan *plan, uint32_t heard, uint64_t now_us);

/* That picture was copied whole. */
void rc3ds_burst_plan_keep(rc3ds_burst_plan *plan, uint32_t number, uint64_t presented_us);

/* The game may have drawn over that picture before all of it was copied. The first few times
   that happens the pictures start over, to be in a row. */
void rc3ds_burst_plan_lose(rc3ds_burst_plan *plan);

/* Whether the game leaves too little time to copy a picture in. */
bool rc3ds_burst_plan_hurries(const rc3ds_burst_plan *plan);

bool rc3ds_burst_plan_done(const rc3ds_burst_plan *plan);

/* What a burst kept: pictures of one size, one after the other, without padding. The height
   of the screen is the height of the pictures. */
typedef struct {
    const uint8_t *pixels;
    rc3ds_screen screen;
    const rc3ds_burst_plan *plan;
} rc3ds_burst_pictures;

/* Takes the pictures. Every call comes from the thread that serves the host. */
typedef struct {
    void *context;
    /* Begins to take them, or as many as there is room for, and returns NULL. Tells why when
       it cannot. */
    const char *(*begin)(void *context, const rc3ds_burst_request *order);
    bool (*done)(void *context);
    /* Takes no more, and returns those kept. */
    rc3ds_burst_pictures (*end)(void *context);
} rc3ds_burst_port;

typedef struct {
    rc3ds_burst_port port;
    rc3ds_screenshot_service *screenshots;
    bool under_way;
    rc3ds_request asked;
    rc3ds_burst_pictures kept;
} rc3ds_burst;

/* The pictures are served as the last screenshot of the service. */
void rc3ds_burst_init(rc3ds_burst *burst, const rc3ds_burst_port *port,
                      rc3ds_screenshot_service *screenshots);

/* Fills RC3DS_BURST_ROUTE_COUNT routes, which use burst from then on. */
void rc3ds_burst_routes(rc3ds_burst *burst, rc3ds_route *routes);

/* Answers who asked for the pictures once there are all. Call it now and then. */
void rc3ds_burst_tend(rc3ds_burst *burst);

/* Ends the burst under way without an answer. */
void rc3ds_burst_abandon(rc3ds_burst *burst);

#endif
