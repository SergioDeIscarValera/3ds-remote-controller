#ifndef RC3DS_AGENT_SCREENS_H
#define RC3DS_AGENT_SCREENS_H

#include "rc3ds/home_screen.h"
#include "rc3ds/screen_log.h"
#include "rc3ds/screens.h"

/* The simulated agent's screens, drawn by the same code as on the console, as a host
   connected to it sees them. */
typedef struct {
    const rc3ds_agent *agent;
    rc3ds_home_identity identity;
    rc3ds_screen_log log;
} agent_screens;

uint32_t agent_screens_show(agent_screens *screens, rc3ds_screens_reader read, void *reader);

#endif
