#include "rc3ds/screen_encoder.h"

void rc3ds_screen_encoder_init(rc3ds_screen_encoder *encoder, void *(*allocate)(size_t size))
{
    encoder->allocate = allocate;
    encoder->encoded = NULL;
    encoder->capacity = 0;
}

static bool reserve(rc3ds_screen_encoder *encoder, size_t size)
{
    if (size <= encoder->capacity)
        return true;
    uint8_t *larger = encoder->allocate(size);
    if (larger == NULL)
        return false;
    encoder->encoded = larger;
    encoder->capacity = size;
    return true;
}

bool rc3ds_screen_encode(rc3ds_screen_encoder *encoder, const rc3ds_picture *picture,
                         rc3ds_span *out)
{
    uint8_t *top = picture->pixels;
    uint8_t *bottom = top + picture->top_size;
    int size = (int)(picture->top_size + picture->bottom_size);
    int bound = LZ4_compressBound(size);

    if (bound <= 0 || !reserve(encoder, (size_t)bound))
        return false;
    rc3ds_pixels_difference(top, top, picture->top_size, rc3ds_pixel_size(picture->top_format));
    rc3ds_pixels_difference(bottom, bottom, picture->bottom_size,
                            rc3ds_pixel_size(picture->bottom_format));
    int length = LZ4_compress_fast_extState(&encoder->lz4, (const char *)picture->pixels,
                                            (char *)encoder->encoded, size, bound, 1);
    *out = (rc3ds_span){encoder->encoded, (uint32_t)length};
    return length > 0;
}
