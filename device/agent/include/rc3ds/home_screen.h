#ifndef RC3DS_HOME_SCREEN_H
#define RC3DS_HOME_SCREEN_H

#include "rc3ds/agent.h"
#include "rc3ds/canvas.h"

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_HOME_NAME_CAPACITY 33
#define RC3DS_HOME_ADDRESS_CAPACITY 16

typedef enum {
    RC3DS_HOME_WAITING,
    RC3DS_HOME_CONNECTED,
    RC3DS_HOME_PAIRING,
    RC3DS_HOME_INSTALLING,
    RC3DS_HOME_LAUNCHING,
    RC3DS_HOME_UPDATING,
    RC3DS_HOME_UPDATED,
    RC3DS_HOME_NOT_LISTENING,
} rc3ds_home_status;

/* What the agent is doing, as the top screen shows it. */
typedef struct {
    rc3ds_home_status status;
    uint64_t title_id;
    uint8_t percent;
    uint32_t code;
    char host[RC3DS_PAIRING_HOST_CAPACITY + 1];
    bool connected;
} rc3ds_home_state;

/* What stays the same while the agent runs. */
typedef struct {
    char address[RC3DS_HOME_ADDRESS_CAPACITY];
    uint16_t port;
    uint32_t build;
    bool discoverable;
    char name[RC3DS_HOME_NAME_CAPACITY];
} rc3ds_home_identity;

typedef struct {
    rc3ds_home_state shown;
    bool drawn;
} rc3ds_home_screen;

/* launching is the title the agent is about to start, or 0. updated says that this build
   was just installed by the one before it: the agent says so while it waits or serves, and
   clears it once it does anything else. */
rc3ds_home_state rc3ds_home_state_of(const rc3ds_agent *agent, bool listening, bool connected,
                                     uint64_t launching, bool *updated);

bool rc3ds_home_state_equal(const rc3ds_home_state *a, const rc3ds_home_state *b);

/* Draws the whole screen the first time, then only the panel and only when the state
   changed. Returns whether any pixel was written. */
bool rc3ds_home_screen_update(rc3ds_home_screen *screen, rc3ds_canvas *canvas,
                              const rc3ds_home_state *state, const rc3ds_home_identity *identity);

#endif
