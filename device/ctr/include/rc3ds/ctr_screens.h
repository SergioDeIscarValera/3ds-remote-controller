#ifndef RC3DS_CTR_SCREENS_H
#define RC3DS_CTR_SCREENS_H

#include "rc3ds/screens.h"

#include <stddef.h>
#include <stdint.h>

/* A copy of both screens, in a buffer that is as large as the largest copy made. allocate
   gives memory that is kept for good. */
typedef struct {
    uint8_t *(*allocate)(size_t size);
    rc3ds_screenshot taken;
    uint8_t *pixels;
    size_t capacity;
} rc3ds_screen_copy;

/* Copies both screens as the display shows them now into copy->taken, raw and
   without padding. Returns zero, or the system's result when they could not be read. */
uint32_t rc3ds_copy_screens(rc3ds_screen_copy *copy);

#endif
