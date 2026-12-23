#ifndef RC3DS_LIVE_H
#define RC3DS_LIVE_H

#include "rc3ds/messages.h"
#include "rc3ds/server.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_LIVE_ROUTE_COUNT 8
#define RC3DS_MEMORY_COPY_SIZE 12u
#define RC3DS_ADDRESS_RANGE_SIZE 8u

typedef enum {
    RC3DS_LIVE_DONE,
    RC3DS_LIVE_UNREACHABLE,   /* the game does not own a range, or may not write it */
    RC3DS_LIVE_NO_FRAME,      /* the game did not reach its main loop in time */
    RC3DS_LIVE_NOT_CRASHED,   /* nothing to resume */
    RC3DS_LIVE_CANNOT_RESUME, /* the crash left no frame to go back to */
} rc3ds_live_result;

/* Where the game's main loop asks for its frames, and what it has on the stack there. */
typedef struct {
    uint32_t loop;
    uint32_t stack;
    uint32_t stack_size;
} rc3ds_live_frame;

/* What to do between two runs of the game's main. */
typedef struct {
    rc3ds_span copies;
    const uint32_t *constructors;
    uint32_t constructor_count;
    bool paused;
} rc3ds_live_restart;

/* The game's memory and frames, as its platform gives them. Addresses are the
   game's own. Every call comes from the thread that serves the host. */
typedef struct {
    void *context;
    uint64_t run;
    uint32_t islands;
    uint32_t islands_size;
    /* The memory behind a range the game can read, or NULL. */
    const void *(*reach)(void *context, uint32_t address, uint32_t size);
    /* Writes what the game may write itself; false when it may not. */
    bool (*write)(void *context, uint32_t address, rc3ds_span data);
    /* Memory that code may run from, or 0. */
    uint32_t (*reserve)(void *context, uint32_t size);
    /* Applies the copies between two frames, through rc3ds_live_copy. */
    rc3ds_live_result (*patch)(void *context, rc3ds_span copies);
    rc3ds_live_frame (*frame)(void *context);
    rc3ds_live_result (*resume)(void *context);
    /* Has main run again; what restart points to is the game's memory and stays. */
    rc3ds_live_result (*restart)(void *context, const rc3ds_live_restart *restart);
    uint32_t (*starts)(void *context);
} rc3ds_live_port;

/* Serves the operations that read and change a game while it runs. */
typedef struct {
    rc3ds_live_port port;
    uint32_t reserved;
} rc3ds_live;

void rc3ds_live_init(rc3ds_live *live, const rc3ds_live_port *port);

/* Fills RC3DS_LIVE_ROUTE_COUNT routes. */
void rc3ds_live_routes(rc3ds_live *live, rc3ds_route *routes);

/* Finds a list that the host left in the game's memory. An empty one may be anywhere. */
bool rc3ds_live_find_list(const rc3ds_live *live, uint32_t address, uint32_t count, uint32_t size,
                          const void **list);

/* The range at index of a list of address_range records. */
rc3ds_address_range rc3ds_live_range_at(const uint8_t *ranges, uint32_t index);

/* One copy of a patch or restart; index counts from 0 to rc3ds_live_copy_count. */
uint32_t rc3ds_live_copy_count(rc3ds_span copies);
rc3ds_memory_copy rc3ds_live_copy_at(rc3ds_span copies, uint32_t index);

#endif
