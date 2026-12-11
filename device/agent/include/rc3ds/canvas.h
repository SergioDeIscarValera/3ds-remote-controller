#ifndef RC3DS_CANVAS_H
#define RC3DS_CANVAS_H

#include "rc3ds/home_assets.h"

#include <stddef.h>
#include <stdint.h>

/* A screen's pixels in the display's own layout: BGR8, column by column from the left,
   each column from the bottom up. Coordinates count from the top left, as the screen is
   seen. */
typedef struct {
    uint8_t *pixels;
    uint16_t width;
    uint16_t height;
} rc3ds_canvas;

void rc3ds_canvas_fill(rc3ds_canvas *canvas, rc3ds_rect area, rc3ds_colour colour);

/* Draws an image as large as the canvas; does nothing to a canvas of another size. */
void rc3ds_canvas_draw_image(rc3ds_canvas *canvas, const rc3ds_rle_image *image);

/* Writes text with the top of its line at (x, y), blending each glyph from paper, the
   colour already under it, to ink. Pixels beyond the canvas are left out. */
void rc3ds_canvas_write(rc3ds_canvas *canvas, const rc3ds_font *font, int x, int y,
                        const char *text, rc3ds_colour ink, rc3ds_colour paper);

/* How many pixels text advances. */
int rc3ds_text_width(const rc3ds_font *font, const char *text);

/* Copies text into out, cut short with "..." when it is wider than width pixels. */
void rc3ds_text_fit(const rc3ds_font *font, const char *text, int width, char *out,
                    size_t capacity);

#endif
