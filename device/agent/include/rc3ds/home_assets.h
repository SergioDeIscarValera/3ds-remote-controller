#ifndef RC3DS_HOME_ASSETS_H
#define RC3DS_HOME_ASSETS_H

/* The artwork of the agent's top screen. tools/brand/screens.py generates the data in
   src/home_assets.c; run it again rather than editing that file. */

#include <stdint.h>

typedef struct {
    uint8_t red;
    uint8_t green;
    uint8_t blue;
} rc3ds_colour;

typedef struct {
    uint16_t x;
    uint16_t y;
    uint16_t width;
    uint16_t height;
} rc3ds_rect;

/* One glyph: its coverage is width x height pixels, row by row from the top, four bits a
   pixel with the high nibble first, each row starting on a new byte. */
typedef struct {
    uint32_t offset;
    uint8_t width;
    uint8_t height;
    int8_t left;
    int8_t top;
    uint8_t advance;
} rc3ds_glyph;

#define RC3DS_FONT_FIRST ' '
#define RC3DS_FONT_LAST '~'

/* A font of the printable ASCII characters. top is the row of a glyph's first pixel below
   the top of the line; characters a font lacks have no pixels and no advance. */
typedef struct {
    uint8_t line_height;
    const rc3ds_glyph *glyphs;
    const uint8_t *coverage;
} rc3ds_font;

/* A whole screen as runs of one palette colour, in the order the display keeps pixels:
   column by column from the left, each column from the bottom up. Each run is two bytes,
   its length less one and its palette index. */
typedef struct {
    uint16_t width;
    uint16_t height;
    const rc3ds_colour *palette;
    const uint8_t *runs;
    uint32_t run_count;
} rc3ds_rle_image;

extern const rc3ds_colour RC3DS_BRAND_INK;
extern const rc3ds_colour RC3DS_BRAND_CARD;
extern const rc3ds_colour RC3DS_BRAND_EDGE;
extern const rc3ds_colour RC3DS_BRAND_GOLD;
extern const rc3ds_colour RC3DS_BRAND_BLOOD;
extern const rc3ds_colour RC3DS_BRAND_CREAM;
extern const rc3ds_colour RC3DS_BRAND_DIM;

/* The top screen's background, with the logo and the name. */
extern const rc3ds_rle_image RC3DS_HOME_BACKGROUND;

/* Where the state goes, flat RC3DS_BRAND_CARD in the background. */
extern const rc3ds_rect RC3DS_HOME_PANEL;

/* Where the address and build go, flat RC3DS_BRAND_INK in the background. */
extern const rc3ds_rect RC3DS_HOME_FOOTER;

/* The state's words. */
extern const rc3ds_font RC3DS_FONT_TEXT;

/* Addresses, title ids, builds and other details. */
extern const rc3ds_font RC3DS_FONT_DETAIL;

/* The pairing code: its digits and the space only. */
extern const rc3ds_font RC3DS_FONT_CODE;

#endif
