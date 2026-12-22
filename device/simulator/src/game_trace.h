#ifndef RC3DS_SIMULATOR_GAME_TRACE_H
#define RC3DS_SIMULATOR_GAME_TRACE_H

#include "rc3ds/live.h"
#include "rc3ds/profile.h"

/* Traces the simulated game, which runs none of the functions that a host hooks. In each
   frame it pretends to call those that have the numbers GAME_TRACE_OUTER and
   GAME_TRACE_INNER, the second twice from the first, which then waits. The second call of the
   second is where the game's memory changes, after it came by the first mark. live has room
   for the events. */
#define GAME_TRACE_OUTER 9u
#define GAME_TRACE_INNER 8u
#define GAME_TRACE_INNER_TICKS 268u
#define GAME_TRACE_WAIT_TICKS 2681u

rc3ds_profile_port game_trace_open(const rc3ds_live_port *live);

/* The game plays a frame, the one with this number. */
void game_trace_frame(uint32_t frame);

#endif
