#ifndef RC3DS_SIMULATOR_GAME_MEMORY_H
#define RC3DS_SIMULATOR_GAME_MEMORY_H

#include "rc3ds/crash.h"
#include "rc3ds/live.h"

#include <stdbool.h>

/* The memory of a 3DS game as the console lays it out: what game.elf in the directory
   loads, when there is one, a heap, and the page that holds a reload's jumps. Nothing
   runs in it; it is there to be read, patched and read again. Resuming forgets crash. */
rc3ds_live_port game_memory_open(const char *directory, rc3ds_crash *crash);

/* Whether the host has had the game start over since the last call, and with its first
   frame held. */
bool game_memory_started_over(bool *paused);

#endif
