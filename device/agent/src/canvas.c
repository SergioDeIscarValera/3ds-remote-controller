#include "rc3ds/canvas.h"

#include <string.h>

enum { PIXEL_SIZE = 3, COVERAGE_LEVELS = 16 };

static const char ELLIPSIS[] = "...";

static size_t offset_of(const rc3ds_canvas *canvas, int x, int y)
{
    return ((size_t)x * canvas->height + (size_t)(canvas->height - 1 - y)) * PIXEL_SIZE;
}

static void put(uint8_t *pixel, rc3ds_colour colour)
{
    pixel[0] = colour.blue;
    pixel[1] = colour.green;
    pixel[2] = colour.red;
}

void rc3ds_canvas_fill(rc3ds_canvas *canvas, rc3ds_rect area, rc3ds_colour colour)
{
    int right = area.x + area.width, bottom = area.y + area.height;

    if (right > canvas->width)
        right = canvas->width;
    if (bottom > canvas->height)
        bottom = canvas->height;
    if (area.x >= right || area.y >= bottom)
        return;
    /* A column is contiguous: fill the first, then copy it into the others. */
    size_t size = (size_t)(bottom - area.y) * PIXEL_SIZE;
    uint8_t *first = canvas->pixels + offset_of(canvas, area.x, bottom - 1);
    for (size_t index = 0; index < size; index += PIXEL_SIZE)
        put(first + index, colour);
    for (int x = area.x + 1; x < right; x++)
        memcpy(canvas->pixels + offset_of(canvas, x, bottom - 1), first, size);
}

void rc3ds_canvas_draw_image(rc3ds_canvas *canvas, const rc3ds_rle_image *image)
{
    if (image->width != canvas->width || image->height != canvas->height)
        return;
    uint8_t *pixel = canvas->pixels;
    const uint8_t *end = pixel + (size_t)canvas->width * canvas->height * PIXEL_SIZE;
    for (uint32_t run = 0; run < image->run_count; run++) {
        size_t length = (size_t)image->runs[run * 2] + 1;
        rc3ds_colour colour = image->palette[image->runs[run * 2 + 1]];
        if ((size_t)(end - pixel) < length * PIXEL_SIZE)
            return;
        for (size_t index = 0; index < length; index++, pixel += PIXEL_SIZE)
            put(pixel, colour);
    }
}

static const rc3ds_glyph *glyph_of(const rc3ds_font *font, char character)
{
    if (character < RC3DS_FONT_FIRST || character > RC3DS_FONT_LAST)
        return NULL;
    return &font->glyphs[character - RC3DS_FONT_FIRST];
}

static uint8_t mix(uint8_t paper, uint8_t ink, unsigned coverage)
{
    return (uint8_t)((paper * (COVERAGE_LEVELS - 1 - coverage) + ink * coverage) /
                     (COVERAGE_LEVELS - 1));
}

static void draw_glyph(rc3ds_canvas *canvas, const rc3ds_font *font, const rc3ds_glyph *glyph,
                       int left, int top, const rc3ds_colour shades[COVERAGE_LEVELS])
{
    const uint8_t *row = font->coverage + glyph->offset;
    size_t row_size = ((size_t)glyph->width + 1) / 2;

    for (int y = 0; y < glyph->height; y++, row += row_size) {
        int screen_y = top + y;
        if (screen_y < 0 || screen_y >= canvas->height)
            continue;
        for (int x = 0; x < glyph->width; x++) {
            int screen_x = left + x;
            unsigned pair = row[x / 2];
            unsigned coverage = (x % 2 == 0 ? pair >> 4 : pair) & 0xFu;
            if (coverage == 0 || screen_x < 0 || screen_x >= canvas->width)
                continue;
            put(canvas->pixels + offset_of(canvas, screen_x, screen_y), shades[coverage]);
        }
    }
}

void rc3ds_canvas_write(rc3ds_canvas *canvas, const rc3ds_font *font, int x, int y,
                        const char *text, rc3ds_colour ink, rc3ds_colour paper)
{
    rc3ds_colour shades[COVERAGE_LEVELS];
    for (unsigned level = 0; level < COVERAGE_LEVELS; level++)
        shades[level] =
            (rc3ds_colour){mix(paper.red, ink.red, level), mix(paper.green, ink.green, level),
                           mix(paper.blue, ink.blue, level)};
    for (; *text != '\0'; text++) {
        const rc3ds_glyph *glyph = glyph_of(font, *text);
        if (glyph == NULL)
            continue;
        draw_glyph(canvas, font, glyph, x + glyph->left, y + glyph->top, shades);
        x += glyph->advance;
    }
}

static int advance_of(const rc3ds_font *font, char character)
{
    const rc3ds_glyph *glyph = glyph_of(font, character);
    return glyph == NULL ? 0 : glyph->advance;
}

int rc3ds_text_width(const rc3ds_font *font, const char *text)
{
    int width = 0;
    for (; *text != '\0'; text++)
        width += advance_of(font, *text);
    return width;
}

void rc3ds_text_fit(const rc3ds_font *font, const char *text, int width, char *out, size_t capacity)
{
    if (capacity == 0)
        return;
    size_t length = strlen(text);
    if (capacity <= sizeof ELLIPSIS && length >= capacity) {
        out[0] = '\0';
        return;
    }
    if (length < capacity && rc3ds_text_width(font, text) <= width) {
        memcpy(out, text, length + 1);
        return;
    }
    int room = width - rc3ds_text_width(font, ELLIPSIS);
    size_t kept = 0;
    for (int used = 0; kept < length && kept + sizeof ELLIPSIS < capacity; kept++) {
        used += advance_of(font, text[kept]);
        if (used > room)
            break;
    }
    memcpy(out, text, kept);
    memcpy(out + kept, ELLIPSIS, sizeof ELLIPSIS);
}
