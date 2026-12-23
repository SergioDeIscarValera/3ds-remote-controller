#ifndef RC3DS_SCREENS_H
#define RC3DS_SCREENS_H

#include "rc3ds/messages.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* One screen as the display reads it: width columns from left to right, each one height
   pixels from the bottom up, and pitch bytes from one column to the next. */
typedef struct {
    const uint8_t *pixels;
    uint32_t pitch;
    uint16_t width;
    uint16_t height;
    uint8_t format;
} rc3ds_screen;

typedef struct {
    rc3ds_screen top;
    rc3ds_screen bottom;
    /* False when a frame may have been half drawn. */
    bool between_frames;
} rc3ds_screens;

/* Reads what both screens show, which holds still only until it returns. */
typedef void (*rc3ds_screens_reader)(void *context, const rc3ds_screens *shown);

/* Does work in the time that everything else leaves over, one piece at a time. */
typedef struct {
    void (*begin)(void (*work)(void *context), void *context);
    /* Puts the work that is not done yet first, and returns once none is left. */
    void (*finish)(void);
} rc3ds_spare_time;

typedef struct {
    /* Calls read once and returns zero, or returns the platform's own code when the screens
       cannot be read. */
    uint32_t (*show)(void *context, rc3ds_screens_reader read, void *reader);
    void *context;
    /* Memory which is kept for good and starts at a word. */
    void *(*allocate)(size_t size);
    /* As show, but shows what there is at once and from any thread, a half drawn frame too. */
    uint32_t (*glance)(void *context, rc3ds_screens_reader read, void *reader);
    /* NULL for a platform that has nothing to spare time from. */
    const rc3ds_spare_time *spare;
} rc3ds_screen_source;

/* Bytes per pixel, or 0 for a value outside the pixel_format enum. */
uint32_t rc3ds_pixel_size(uint8_t format);

/* Bytes of a column without the padding that may follow it. */
uint32_t rc3ds_screen_column_size(const rc3ds_screen *screen);

/* Bytes of the screen without any padding. */
uint32_t rc3ds_screen_size(const rc3ds_screen *screen);

/* Copies the screen without any padding, and returns the end of the copy. */
uint8_t *rc3ds_screen_copy(uint8_t *to, const rc3ds_screen *screen);

/* Replaces each byte with its difference from the same byte of the pixel before it, modulo
   256; the first pixel stays as it is. Both start at a word and size is a multiple of one.
   to may be from. */
void rc3ds_pixels_difference(void *to, const void *from, size_t size, uint32_t pixel_size);

#endif
