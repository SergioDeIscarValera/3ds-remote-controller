#include "rc3ds/screen_encoder.h"

void rc3ds_screen_encoder_init(rc3ds_screen_encoder *encoder, void *(*allocate)(size_t size))
{
    encoder->allocate = allocate;
    encoder->encoded = NULL;
    encoder->capacity = 0;
}

void rc3ds_pixels_difference(uint8_t *pixels, size_t size, size_t pixel_size)
{
    for (size_t index = size; index > pixel_size; index--)
        pixels[index - 1] = (uint8_t)(pixels[index - 1] - pixels[index - 1 - pixel_size]);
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

bool rc3ds_screen_encode(rc3ds_screen_encoder *encoder, rc3ds_screenshot *shot, rc3ds_span *out)
{
    const rc3ds_screenshot_response *layout = &shot->layout;
    size_t top_size = rc3ds_top_screen_size(layout);
    int size = (int)layout->size;
    int bound = LZ4_compressBound(size);

    if (bound <= 0 || !reserve(encoder, (size_t)bound))
        return false;
    rc3ds_pixels_difference(shot->pixels, top_size, rc3ds_pixel_size(layout->top_format));
    rc3ds_pixels_difference(shot->pixels + top_size, layout->size - top_size,
                            rc3ds_pixel_size(layout->bottom_format));
    int length = LZ4_compress_fast_extState(&encoder->lz4, (const char *)shot->pixels,
                                            (char *)encoder->encoded, size, bound, 1);
    *out = (rc3ds_span){encoder->encoded, (uint32_t)length};
    return length > 0;
}
