#ifndef RC3DS_SCREENS_H
#define RC3DS_SCREENS_H

#include "rc3ds/messages.h"

#include <stddef.h>
#include <stdint.h>

/* Both screens as the screenshot operation describes them; encoding and size
   describe the pixels as they are, before any encoding. */
typedef struct {
    rc3ds_screenshot_response layout;
    uint8_t *pixels;
} rc3ds_screenshot;

typedef struct {
    /* Returns zero, or the platform's own code when the screens could not be read.
       The pixels stay in place until the next call; the probe may change them. */
    uint32_t (*capture)(void *context, rc3ds_screenshot *out);
    void *context;
    /* Memory for an encoded screenshot, which is kept for good. */
    void *(*allocate)(size_t size);
} rc3ds_screen_source;

/* Bytes per pixel, or 0 for a value outside the pixel_format enum. */
uint32_t rc3ds_pixel_size(uint8_t format);

/* Bytes of the top screen, which comes first in the pixels. */
size_t rc3ds_top_screen_size(const rc3ds_screenshot_response *layout);

#endif
