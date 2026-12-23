#include "rc3ds/screens.h"

#include "rc3ds/cache_lines.h"

#include <string.h>

#ifdef __ARM_FEATURE_SIMD32
#include <arm_acle.h>
#endif

#define WORD_BITS 32u
#define WORDS_PER_LINE (RC3DS_CACHE_LINE_SIZE / sizeof(uint32_t))

uint32_t rc3ds_pixel_size(uint8_t format)
{
    switch (format) {
    case RC3DS_PIXEL_FORMAT_RGBA8:
        return 4;
    case RC3DS_PIXEL_FORMAT_BGR8:
        return 3;
    case RC3DS_PIXEL_FORMAT_RGB565:
    case RC3DS_PIXEL_FORMAT_RGB5A1:
    case RC3DS_PIXEL_FORMAT_RGBA4:
        return 2;
    default:
        return 0;
    }
}

uint32_t rc3ds_screen_column_size(const rc3ds_screen *screen)
{
    return screen->height * rc3ds_pixel_size(screen->format);
}

uint32_t rc3ds_screen_size(const rc3ds_screen *screen)
{
    return screen->width * rc3ds_screen_column_size(screen);
}

uint8_t *rc3ds_screen_copy(uint8_t *to, const rc3ds_screen *screen)
{
    uint32_t column_size = rc3ds_screen_column_size(screen);
    uint32_t size = rc3ds_screen_size(screen);

    if (screen->pitch == column_size && size % RC3DS_CACHE_LINE_SIZE == 0) {
        rc3ds_lines_copy(to, screen->pixels, size);
        return to + size;
    }
    for (uint32_t column = 0; column < screen->width; column++, to += column_size)
        memcpy(to, screen->pixels + column * screen->pitch, column_size);
    return to;
}

/* Takes each byte of right from the same byte of left, modulo 256. */
static inline uint32_t bytes_less(uint32_t left, uint32_t right)
{
#ifdef __ARM_FEATURE_SIMD32
    return __usub8(left, right);
#else
    const uint32_t highest = 0x80808080u;
    return ((left | highest) - (right & ~highest)) ^ ((left ^ ~right) & highest);
#endif
}

/* The bytes one pixel before those of word, which last came before. */
static inline uint32_t a_pixel_before(uint32_t last, uint32_t word, uint32_t pixel_bits)
{
    return pixel_bits == WORD_BITS ? last : last >> (WORD_BITS - pixel_bits) | word << pixel_bits;
}

/* Inlined where pixel_bits is known, which spares each word a shift by a register. */
static inline __attribute__((always_inline)) void
words_difference(uint32_t *to, const uint32_t *from, size_t words, uint32_t pixel_bits)
{
    uint32_t last = 0;
    for (size_t index = 0; index < words; index++) {
        uint32_t word = from[index];
        if (index % WORDS_PER_LINE == 0)
            __builtin_prefetch(from + index + 2 * WORDS_PER_LINE);
        to[index] = bytes_less(word, a_pixel_before(last, word, pixel_bits));
        last = word;
    }
}

void rc3ds_pixels_difference(void *to, const void *from, size_t size, uint32_t pixel_size)
{
    size_t words = size / sizeof(uint32_t);
    if (pixel_size == 2)
        words_difference(to, from, words, 16);
    else if (pixel_size == 3)
        words_difference(to, from, words, 24);
    else
        words_difference(to, from, words, 32);
}
