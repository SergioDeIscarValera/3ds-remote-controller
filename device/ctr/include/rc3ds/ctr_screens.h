#ifndef RC3DS_CTR_SCREENS_H
#define RC3DS_CTR_SCREENS_H

#include "rc3ds/screens.h"

#include <3ds.h>
#include <stdint.h>

/* Calls read once with what the display shows now, and between_frames as the caller knows it:
   the processor may be drawing if it is false.
   Returns zero, or the system's result when the screens could not be read. */
uint32_t rc3ds_show_screens(rc3ds_screens_reader read, void *reader, bool between_frames);

/* The same with these framebuffers, which the display need not show yet. */
uint32_t rc3ds_show_framebuffers(const GSPGPU_CaptureInfo *framebuffers, rc3ds_screens_reader read,
                                 void *reader, bool between_frames);

#endif
