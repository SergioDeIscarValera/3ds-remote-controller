#ifndef RC3DS_ROOM_CTR_H
#define RC3DS_ROOM_CTR_H

#include <stdint.h>

/* Memory for the probe that the game's allocator never hears of, from the end of the
   heap that it has not reached. A game that goes back in time has its allocator go back
   too, which must not find memory of the probe there. What is taken is never given back. */
uint32_t ctr_room_left(void);

/* Has the allocator keep what it reached. A game that goes back to when its heap reached
   further must not find there what was taken since. */
void ctr_room_open(void);

/* Starts at a page and is not cleared. NULL when the game's allocator left no such room. */
void *ctr_room_take(uint32_t size);

/* Makes room that was taken larger by whole pages and returns where it starts now, which is
   further down. NULL when more was taken since, or when there is no such room. */
void *ctr_room_extend(void *taken, uint32_t by);

#endif
