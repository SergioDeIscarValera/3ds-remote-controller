#ifndef RC3DS_SPARE_CTR_H
#define RC3DS_SPARE_CTR_H

#include "rc3ds/screens.h"

#include <stdbool.h>

/* Work for the time that the game leaves over: on a thread that goes after all of the game's
   own, until it is in a hurry and gets hurried_priority. The calls below, and those of what
   this returns, come from one thread. Returns NULL without memory for it. */
const rc3ds_spare_time *ctr_spare_open(int hurried_priority);

/* Whether there is work left. Call it now and then while there is: work that takes too long
   is hurried. */
bool ctr_spare_busy(void);

/* Does the work there and waits for it, or does it here when there is work left. */
void ctr_spare_run(void (*work)(void *context), void *context);

/* Someone waits for what the work holds. The work itself may call it, which does nothing. */
void ctr_spare_hurry(void);

void ctr_spare_close(void);

#endif
