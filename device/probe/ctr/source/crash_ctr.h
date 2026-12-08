#ifndef RC3DS_CRASH_CTR_H
#define RC3DS_CRASH_CTR_H

#include "rc3ds/crash.h"

#include <stdbool.h>

const rc3ds_crash *ctr_crash(void);

/* Catches CPU exceptions from the calling thread on, which for the main thread
   means every thread that sets no handler of its own. After a crash the
   crashing thread waits until leave_now returns true, or 30 s, then exits so
   the game returns to the agent. */
void ctr_crash_watch(bool (*leave_now)(void));

#endif
