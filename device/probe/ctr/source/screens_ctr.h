#ifndef RC3DS_SCREENS_CTR_H
#define RC3DS_SCREENS_CTR_H

#include "rc3ds/screens.h"

#include <3ds.h>

/* The probe's screen source; its context is the game's pacer. Has the game's thread read the
   frame both screens show, once the game ends a short step that it was told to run, and waits
   for it. When the game does not reach its main loop in time, reads them itself. */
uint32_t ctr_screens_show(void *pacer, rc3ds_screens_reader read, void *reader);

/* A rc3ds_screen_source's glance. */
uint32_t ctr_screens_glance(void *context, rc3ds_screens_reader read, void *reader);

/* A picture that the game presented, and when. */
typedef struct {
    GSPGPU_CaptureInfoEntry framebuffer;
    u64 at;
} ctr_presented_picture;

/* Gives the last one of a screen and how many it has presented there, 0 before the first. The
   game may draw over it from the next on. */
uint32_t ctr_screens_presented(gfxScreen_t screen, ctr_presented_picture *picture);

/* Memory for its pixels, which the game's allocator never hears of. */
void *ctr_screens_allocate(size_t size);

#endif
