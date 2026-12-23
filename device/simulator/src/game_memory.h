#ifndef RC3DS_SIMULATOR_GAME_MEMORY_H
#define RC3DS_SIMULATOR_GAME_MEMORY_H

#include "rc3ds/crash.h"
#include "rc3ds/history.h"
#include "rc3ds/live.h"

#include <stdbool.h>
#include <stdint.h>

#define GAME_MEMORY_RANGES_MOST 8u

#define GAME_MEMORY_FRAMES_A_COUNT 8u

/* The memory of a 3DS game as the console lays it out: what game.elf in the directory
   loads, when there is one, a heap, and the page that holds a reload's jumps. Nothing
   runs in it but game_memory_frame; it is there to be read, patched and read again.
   Resuming forgets crash. */
rc3ds_live_port game_memory_open(const char *directory, rc3ds_crash *crash);

/* The game runs a frame: the first word of the heap counts every
   GAME_MEMORY_FRAMES_A_COUNT of them. */
void game_memory_frame(uint32_t frame);

/* Fills in where the game's variables and heap lie, and returns how many ranges there are. */
uint32_t game_memory_ranges(rc3ds_memory_range *ranges);

/* Whether the host has had the game start over since the last call, and with its first
   frame held. */
bool game_memory_started_over(bool *paused);

#endif
