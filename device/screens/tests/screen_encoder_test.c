#include "check.h"
#include "lz4.h"
#include "rc3ds/screen_encoder.h"

#include <stdlib.h>
#include <string.h>

enum { WIDTH = 64, HEIGHT = 48, TOP_BYTES = WIDTH * HEIGHT * 3, BOTTOM_BYTES = WIDTH * HEIGHT * 2 };

static void each_byte_becomes_its_difference_from_the_pixel_before(void)
{
    uint8_t pixels[] = {10, 20, 30, 11, 22, 33, 5, 22, 40};
    const uint8_t expected[] = {10, 20, 30, 1, 2, 3, 250, 0, 7};

    rc3ds_pixels_difference(pixels, sizeof pixels, 3);

    CHECK(memcmp(pixels, expected, sizeof pixels) == 0);
}

static void less_than_two_pixels_stay_as_they_are(void)
{
    uint8_t pixels[] = {7, 9};

    rc3ds_pixels_difference(pixels, sizeof pixels, 2);
    rc3ds_pixels_difference(pixels, 1, 3);
    rc3ds_pixels_difference(pixels, 0, 3);

    CHECK(pixels[0] == 7 && pixels[1] == 9);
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
    static uint8_t pixels[TOP_BYTES + BOTTOM_BYTES];
    static uint8_t expected[TOP_BYTES + BOTTOM_BYTES];
    static uint8_t decoded[TOP_BYTES + BOTTOM_BYTES];
    static rc3ds_screen_encoder encoder;
    rc3ds_span block = {0};
    rc3ds_screenshot shot = {
        .layout =
            {
                .top_format = RC3DS_PIXEL_FORMAT_BGR8,
                .top_width = WIDTH,
                .bottom_format = RC3DS_PIXEL_FORMAT_RGB565,
                .bottom_width = WIDTH,
                .height = HEIGHT,
                .size = TOP_BYTES + BOTTOM_BYTES,
            },
        .pixels = pixels,
    };
    draw_gradient(pixels);
    draw_gradient(expected);
    rc3ds_pixels_difference(expected, TOP_BYTES, 3);
    rc3ds_pixels_difference(expected + TOP_BYTES, BOTTOM_BYTES, 2);
    rc3ds_screen_encoder_init(&encoder, malloc);

    CHECK(rc3ds_screen_encode(&encoder, &shot, &block));

    CHECK(block.length > 0 && block.length < sizeof pixels / 10);
    CHECK(LZ4_decompress_safe((const char *)block.data, (char *)decoded, (int)block.length,
                              (int)sizeof decoded) == (int)sizeof decoded);
    CHECK(memcmp(decoded, expected, sizeof decoded) == 0);
    free(encoder.encoded);
}

int main(void)
{
    RUN(each_byte_becomes_its_difference_from_the_pixel_before);
    RUN(less_than_two_pixels_stay_as_they_are);
    RUN(an_encoded_gradient_is_small_and_decodes_back);
    return check_failures == 0 ? 0 : 1;
}
