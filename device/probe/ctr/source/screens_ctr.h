#ifndef RC3DS_SCREENS_CTR_H
#define RC3DS_SCREENS_CTR_H

#include "rc3ds/probe.h"

/* The probe's screen source. Asks the game's thread for the frame both screens
   show and waits for it; when the game does not reach its main loop in time,
   reads the screens itself. */
uint32_t ctr_screens_capture(void *context, rc3ds_screenshot *out);

/* Memory for its pixels, which the game's allocator never hears of. */
void *ctr_screens_allocate(size_t size);

#endif
