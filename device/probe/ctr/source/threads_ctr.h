#ifndef RC3DS_THREADS_CTR_H
#define RC3DS_THREADS_CTR_H

#include "rc3ds/history.h"

#include <stdbool.h>
#include <stdint.h>

#define CTR_THREADS_MOST 24u

/* Also for a thread that libctru did not start, for which threadGetCurrent stops the game. */
bool ctr_on_the_main_thread(void);

/* Whether a thread besides the main one began or ended since the last call. */
bool ctr_threads_changed(void);

/* The memory in which those that live have their stacks, in order. ranges has room for
   CTR_THREADS_MOST. */
uint32_t ctr_threads_memory(rc3ds_memory_range *ranges);

#endif
