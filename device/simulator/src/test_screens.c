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

void test_screens_show(const uint32_t *mark, rc3ds_screens_reader read, void *reader)
{
    static uint8_t pixels[TOP_BYTES + BOTTOM_BYTES];

    draw(pixels);
    for (unsigned byte = 0; mark != NULL && byte < 3u; byte++)
        pixels[byte] = (uint8_t)(*mark >> 8u * byte);
    read(reader, &(rc3ds_screens){
                     .top = {pixels, HEIGHT * 3, TOP_WIDTH, HEIGHT, RC3DS_PIXEL_FORMAT_BGR8},
                     .bottom = {pixels + TOP_BYTES, HEIGHT * 2, BOTTOM_WIDTH, HEIGHT,
                                RC3DS_PIXEL_FORMAT_RGB565},
                     .between_frames = true,
                 });
}
