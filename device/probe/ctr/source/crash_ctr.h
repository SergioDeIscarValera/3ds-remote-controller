#ifndef RC3DS_CRASH_CTR_H
#define RC3DS_CRASH_CTR_H

#include "rc3ds/crash.h"
#include "rc3ds/live.h"

#include <stdbool.h>

const rc3ds_crash *ctr_crash(void);

/* Catches CPU exceptions from the calling thread on, which for the main thread
   means every thread that sets no handler of its own. After a crash the
   crashing thread waits until leave_now returns true, or 30 s, then exits so
   the game returns to the agent. */
void ctr_crash_watch(bool (*leave_now)(void));

/* A crash that no other than the end of the game can leave: on another thread than main. */
bool ctr_crash_holds_the_game(void);

/* Forgets the crash and sends the main thread back to the start of its frame.
   Called from the probe's thread, which waits until the main thread has left. */
rc3ds_live_result ctr_crash_resume(void);

#endif
