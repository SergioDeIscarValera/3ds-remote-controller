#include "check.h"
#include "lz4.h"
#include "rc3ds/screen_encoder.h"

#include <stdlib.h>
#include <string.h>

enum { WIDTH = 64, HEIGHT = 48, TOP_BYTES = WIDTH * HEIGHT * 3, BOTTOM_BYTES = WIDTH * HEIGHT * 2 };
enum { LONGEST = 256 };

static void check_difference(size_t size, uint32_t pixel_size, bool in_place)
{
    _Alignas(uint32_t) uint8_t pixels[LONGEST] = {0};
    _Alignas(uint32_t) uint8_t copy[LONGEST];
    uint8_t expected[LONGEST];
    for (size_t index = 0; index < size; index++) {
        pixels[index] = (uint8_t)(index * index * 37 + index / 5);
        uint8_t before = index < pixel_size ? 0 : pixels[index - pixel_size];
        expected[index] = (uint8_t)(pixels[index] - before);
    }

    uint8_t *to = in_place ? pixels : copy;
    rc3ds_pixels_difference(to, pixels, size, pixel_size);

    CHECK(memcmp(to, expected, size) == 0);
}

static void each_byte_becomes_its_difference_from_the_pixel_before(void)
{
    for (uint32_t pixel_size = 2; pixel_size <= 4; pixel_size++) {
        for (size_t size = 0; size <= LONGEST; size += 4) {
            check_difference(size, pixel_size, true);
            check_difference(size, pixel_size, false);
        }
    }
}

static void draw_gradient(uint8_t *pixels)
{
    for (size_t index = 0; index < TOP_BYTES; index += 3) {
        size_t pixel = index / 3;
        pixels[index] = (uint8_t)(pixel % HEIGHT * 5);
        pixels[index + 1] = (uint8_t)(pixel / HEIGHT * 3);
        pixels[index + 2] = 0x40;
    }
    for (size_t index = 0; index < BOTTOM_BYTES; index += 2) {
        pixels[TOP_BYTES + index] = (uint8_t)(index / 2 % 7);
        pixels[TOP_BYTES + index + 1] = 0x84;
    }
}

static void an_encoded_gradient_is_small_and_decodes_back(void)
{
    static _Alignas(uint32_t) uint8_t pixels[TOP_BYTES + BOTTOM_BYTES];
    static _Alignas(uint32_t) uint8_t expected[TOP_BYTES + BOTTOM_BYTES];
    static uint8_t decoded[TOP_BYTES + BOTTOM_BYTES];
    static rc3ds_screen_encoder encoder;
    rc3ds_span block = {0};
    rc3ds_picture picture = {
        .pixels = pixels,
        .top_size = TOP_BYTES,
        .bottom_size = BOTTOM_BYTES,
        .top_format = RC3DS_PIXEL_FORMAT_BGR8,
        .bottom_format = RC3DS_PIXEL_FORMAT_RGB565,
    };
    draw_gradient(pixels);
    draw_gradient(expected);
    rc3ds_pixels_difference(expected, expected, TOP_BYTES, 3);
    rc3ds_pixels_difference(expected + TOP_BYTES, expected + TOP_BYTES, BOTTOM_BYTES, 2);
    rc3ds_screen_encoder_init(&encoder, malloc);

    CHECK(rc3ds_screen_encode(&encoder, &picture, &block));

    CHECK(block.length > 0 && block.length < sizeof pixels / 10);
    CHECK(LZ4_decompress_safe((const char *)block.data, (char *)decoded, (int)block.length,
                              (int)sizeof decoded) == (int)sizeof decoded);
    CHECK(memcmp(decoded, expected, sizeof decoded) == 0);
    free(encoder.encoded);
}

int main(void)
{
    RUN(each_byte_becomes_its_difference_from_the_pixel_before);
    RUN(an_encoded_gradient_is_small_and_decodes_back);
    return check_failures == 0 ? 0 : 1;
}
