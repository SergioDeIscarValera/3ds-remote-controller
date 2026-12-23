#ifndef RC3DS_SCREEN_ENCODER_H
#define RC3DS_SCREEN_ENCODER_H

#include "lz4.h"
#include "rc3ds/message.h"
#include "rc3ds/screens.h"

#include <stdbool.h>

/* Its buffer is as large as the largest picture needed. allocate gives memory that is kept
   for good. */
typedef struct {
    LZ4_stream_t lz4;
    void *(*allocate)(size_t size);
    uint8_t *encoded;
    size_t capacity;
} rc3ds_screen_encoder;

/* Whole columns of both screens, those of the top one first. */
typedef struct {
    uint8_t *pixels;
    uint32_t top_size;
    uint32_t bottom_size;
    uint8_t top_format;
    uint8_t bottom_format;
} rc3ds_picture;

void rc3ds_screen_encoder_init(rc3ds_screen_encoder *encoder, void *(*allocate)(size_t size));

/* Encodes the picture as lz4_delta, changing its pixels in place. Returns false when there is
   not enough memory; otherwise *out holds the block until the next call. */
bool rc3ds_screen_encode(rc3ds_screen_encoder *encoder, const rc3ds_picture *picture,
                         rc3ds_span *out);

#endif
