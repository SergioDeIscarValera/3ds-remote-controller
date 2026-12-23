#ifndef RC3DS_CLOCK_CTR_H
#define RC3DS_CLOCK_CTR_H

#include <3ds/types.h>

#include <stdbool.h>

/* The time as the system has it, whatever the game is told. */
u64 ctr_clock_now(void);

/* The game's main thread enters the probe, or leaves it to play a frame. What it asks in
   between is not the game's to know. */
void ctr_clock_enter_probe(void);
void ctr_clock_leave_probe(void);

/* Whether the main thread is in a frame of the game, and not in the probe. */
bool ctr_clock_in_the_game(void);

/* The game was held for so long, which its clock leaves out. */
void ctr_clock_skip(u64 ticks);

#endif
