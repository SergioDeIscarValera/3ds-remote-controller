#ifndef RC3DS_SCREENS_CTR_H
#define RC3DS_SCREENS_CTR_H

#include "rc3ds/probe.h"

void ctr_screens_init(void);

/* The probe's screen source. Asks the game's thread for the frame both screens
   show and waits for it; when the game does not reach its main loop in time,
   reads the screens itself. */
uint32_t ctr_screens_capture(void *context, rc3ds_screenshot *out);

/* Called by the game's thread from its main loop, where no frame is being drawn. */
void ctr_screens_between_frames(void);

#endif
