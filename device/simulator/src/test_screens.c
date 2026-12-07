#include "test_screens.h"

#define HEIGHT 240
#define TOP_WIDTH 400
#define BOTTOM_WIDTH 320
#define TOP_BYTES (TOP_WIDTH * HEIGHT * 3)
#define BOTTOM_BYTES (BOTTOM_WIDTH * HEIGHT * 2)

/* Where the display keeps pixel (x, y): column by column, each from the bottom up. */
static size_t offset_of(unsigned x, unsigned y, unsigned pixel_size)
{
    return ((size_t)x * HEIGHT + (HEIGHT - 1u - y)) * pixel_size;
}

static void draw(uint8_t *pixels)
{
    for (unsigned x = 0; x < TOP_WIDTH; x++) {
        for (unsigned y = 0; y < HEIGHT; y++) {
            uint8_t *pixel = pixels + offset_of(x, y, 3);
            pixel[0] = (uint8_t)(0x11u + (x >= 256u ? 0x80u : 0u));
            pixel[1] = (uint8_t)y;
            pixel[2] = (uint8_t)(x & 0xFFu);
        }
    }
    uint8_t *bottom = pixels + TOP_BYTES;
    for (unsigned x = 0; x < BOTTOM_WIDTH; x++) {
        for (unsigned y = 0; y < HEIGHT; y++) {
            unsigned value = (x & 31u) << 11 | (y & 63u) << 5 | (x / 32u);
            uint8_t *pixel = bottom + offset_of(x, y, 2);
            pixel[0] = (uint8_t)(value & 0xFFu);
            pixel[1] = (uint8_t)(value >> 8);
        }
    }
}

uint32_t test_screens_capture(void *context, rc3ds_screenshot *out)
{
    static uint8_t pixels[TOP_BYTES + BOTTOM_BYTES];
    static bool drawn = false;

    (void)context;
    if (!drawn) {
        draw(pixels);
        drawn = true;
    }
    out->pixels = pixels;
    out->layout = (rc3ds_screenshot_response){
        .top_format = RC3DS_PIXEL_FORMAT_BGR8,
        .top_width = TOP_WIDTH,
        .bottom_format = RC3DS_PIXEL_FORMAT_RGB565,
        .bottom_width = BOTTOM_WIDTH,
        .height = HEIGHT,
        .size = TOP_BYTES + BOTTOM_BYTES,
        .between_frames = 1,
    };
    return 0;
}
