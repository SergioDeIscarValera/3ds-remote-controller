#ifndef RC3DS_LIVE_CTR_H
#define RC3DS_LIVE_CTR_H

#include "rc3ds/live.h"

/* The game's own memory, and Luma3DS's kernel calls to change code in it. run tells
   this run of the game from any other. */
rc3ds_live_port ctr_live_port(uint64_t run);

/* Makes the copies at once, for a main thread that runs none of what they change. */
bool ctr_live_apply(rc3ds_span copies);

/* Writes back and empties the caches of data and instructions. */
void ctr_live_flush_caches(void);

#endif
