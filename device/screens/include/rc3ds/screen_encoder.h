#ifndef RC3DS_SCREEN_ENCODER_H
#define RC3DS_SCREEN_ENCODER_H

#include "lz4.h"
#include "rc3ds/screens.h"

#include <stdbool.h>

/* Its buffer is as large as the largest screenshot needed. allocate gives memory that is
   kept for good. */
typedef struct {
    LZ4_stream_t lz4;
    void *(*allocate)(size_t size);
    uint8_t *encoded;
    size_t capacity;
} rc3ds_screen_encoder;

void rc3ds_screen_encoder_init(rc3ds_screen_encoder *encoder, void *(*allocate)(size_t size));

/* Replaces each byte with its difference from the same byte of the pixel before
   it, modulo 256; the first pixel stays as it is. */
void rc3ds_pixels_difference(uint8_t *pixels, size_t size, size_t pixel_size);

/* Encodes shot as lz4_delta, changing its pixels in place. Returns false when
   there is not enough memory; otherwise *out holds the block until the next call. */
bool rc3ds_screen_encode(rc3ds_screen_encoder *encoder, rc3ds_screenshot *shot, rc3ds_span *out);

#endif
