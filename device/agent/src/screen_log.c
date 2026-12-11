#include "rc3ds/screen_log.h"

#include <stdarg.h>
#include <stdio.h>

enum { MARGIN = 8, HEADER_Y = 6, RULE_Y = 44, LINES_Y = 50 };

static const char *const KEYS[] = {
    "START exits",
    "Hold L+R+START for 2 s to forget hosts",
};

void rc3ds_screen_log_add(rc3ds_screen_log *log, rc3ds_log_tone tone, const char *format, ...)
{
    size_t slot = (log->first + log->count) % RC3DS_LOG_LINE_COUNT;
    if (log->count == RC3DS_LOG_LINE_COUNT)
        log->first = (log->first + 1) % RC3DS_LOG_LINE_COUNT;
    else
        log->count++;

    rc3ds_log_line *line = &log->lines[slot];
    va_list arguments;
    va_start(arguments, format);
    vsnprintf(line->text, sizeof line->text, format, arguments);
    va_end(arguments);
    line->tone = tone;
    log->changed = true;
}

static rc3ds_colour ink_of(rc3ds_log_tone tone)
{
    switch (tone) {
    case RC3DS_LOG_GOOD:
        return RC3DS_BRAND_GOLD;
    case RC3DS_LOG_BAD:
        return RC3DS_BRAND_BLOOD;
    case RC3DS_LOG_NOTE:
        break;
    }
    return RC3DS_BRAND_CREAM;
}

static void write_line(rc3ds_canvas *canvas, int y, const char *text, rc3ds_colour ink)
{
    char fitted[RC3DS_LOG_LINE_CAPACITY];
    rc3ds_text_fit(&RC3DS_FONT_DETAIL, text, canvas->width - 2 * MARGIN, fitted, sizeof fitted);
    rc3ds_canvas_write(canvas, &RC3DS_FONT_DETAIL, MARGIN, y, fitted, ink, RC3DS_BRAND_INK);
}

static void draw_keys(rc3ds_canvas *canvas)
{
    rc3ds_canvas_fill(canvas, (rc3ds_rect){0, 0, canvas->width, canvas->height}, RC3DS_BRAND_INK);
    int y = HEADER_Y;
    for (size_t index = 0; index < sizeof KEYS / sizeof KEYS[0]; index++) {
        write_line(canvas, y, KEYS[index], RC3DS_BRAND_DIM);
        y += RC3DS_FONT_DETAIL.line_height;
    }
    rc3ds_canvas_fill(canvas,
                      (rc3ds_rect){MARGIN, RULE_Y, (uint16_t)(canvas->width - 2 * MARGIN), 1},
                      RC3DS_BRAND_EDGE);
}

bool rc3ds_screen_log_draw(rc3ds_screen_log *log, rc3ds_canvas *canvas)
{
    if (log->drawn && !log->changed)
        return false;
    if (!log->drawn)
        draw_keys(canvas);
    rc3ds_canvas_fill(canvas,
                      (rc3ds_rect){0, LINES_Y, canvas->width, (uint16_t)(canvas->height - LINES_Y)},
                      RC3DS_BRAND_INK);
    int y = LINES_Y;
    for (size_t index = 0; index < log->count; index++) {
        const rc3ds_log_line *line = &log->lines[(log->first + index) % RC3DS_LOG_LINE_COUNT];
        write_line(canvas, y, line->text, ink_of(line->tone));
        y += RC3DS_FONT_DETAIL.line_height;
    }
    log->drawn = true;
    log->changed = false;
    return true;
}
