#ifndef RC3DS_SCREENS_CTR_H
#define RC3DS_SCREENS_CTR_H

#include "rc3ds/screens.h"

/* The probe's screen source. Has the game's thread read the frame both screens show and
   waits for it; when the game does not reach its main loop in time, reads them itself. */
uint32_t ctr_screens_show(void *context, rc3ds_screens_reader read, void *reader);

/* Memory for its pixels, which the game's allocator never hears of. */
void *ctr_screens_allocate(size_t size);

#endif
