#ifndef RC3DS_POSIX_PLATFORM_H
#define RC3DS_POSIX_PLATFORM_H

#include "agent_screens.h"
#include "rc3ds/platform.h"

#include <stdio.h>

#define POSIX_PLATFORM_REFUSAL 0xC8E083FCu

/* A stand-in console that keeps its state as files in one directory:
     installed.cia   the last title installed
     events.log      one line per install, abort, launch and delete
     refuse-install  when present, installs are refused with POSIX_PLATFORM_REFUSAL
   Launching or deleting title 0 is refused the same way. */
typedef struct {
    const char *directory;
    FILE *install;
    size_t install_size;
    uint64_t launched; /* the last title launched, until the simulator takes note */
    agent_screens *screens;
} posix_platform_state;

rc3ds_platform posix_platform(posix_platform_state *state);

#endif
