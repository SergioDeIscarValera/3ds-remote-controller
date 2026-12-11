#include "check.h"
#include "rc3ds/screen_log.h"

#include <string.h>

enum { WIDTH = 320, HEIGHT = 240, PIXEL_SIZE = 3, SCREEN_BYTES = WIDTH * HEIGHT * PIXEL_SIZE };

static uint8_t pixels[SCREEN_BYTES];
static uint8_t before[SCREEN_BYTES];
static rc3ds_canvas canvas = {pixels, WIDTH, HEIGHT};

static const rc3ds_log_line *line_at(const rc3ds_screen_log *log, size_t index)
{
    return &log->lines[(log->first + index) % RC3DS_LOG_LINE_COUNT];
}

static bool shows_colour(rc3ds_colour colour)
{
    for (size_t offset = 0; offset < SCREEN_BYTES; offset += PIXEL_SIZE)
        if (pixels[offset] == colour.blue && pixels[offset + 1] == colour.green &&
            pixels[offset + 2] == colour.red)
            return true;
    return false;
}

static void keeps_the_newest_lines_once_full(void)
{
    rc3ds_screen_log log = {0};
    for (int index = 0; index < RC3DS_LOG_LINE_COUNT + 3; index++)
        rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "line %d", index);

    CHECK(log.count == RC3DS_LOG_LINE_COUNT);
    CHECK(strcmp(line_at(&log, 0)->text, "line 3") == 0);
    CHECK(strcmp(line_at(&log, RC3DS_LOG_LINE_COUNT - 1)->text, "line 13") == 0);
}

static void a_long_line_is_cut_to_its_capacity(void)
{
    rc3ds_screen_log log = {0};
    char long_text[RC3DS_LOG_LINE_CAPACITY * 2];
    memset(long_text, 'x', sizeof long_text - 1);
    long_text[sizeof long_text - 1] = '\0';

    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "%s", long_text);

    CHECK(strlen(line_at(&log, 0)->text) == RC3DS_LOG_LINE_CAPACITY - 1);
}

static void draws_only_when_a_line_was_added(void)
{
    rc3ds_screen_log log = {0};
    memset(pixels, 0, sizeof pixels);

    CHECK(rc3ds_screen_log_draw(&log, &canvas));
    memcpy(before, pixels, sizeof pixels);
    CHECK(!rc3ds_screen_log_draw(&log, &canvas));
    CHECK(memcmp(before, pixels, sizeof pixels) == 0);

    rc3ds_screen_log_add(&log, RC3DS_LOG_GOOD, "paired with workstation");
    CHECK(rc3ds_screen_log_draw(&log, &canvas));
    CHECK(memcmp(before, pixels, sizeof pixels) != 0);
    CHECK(!rc3ds_screen_log_draw(&log, &canvas));
}

static void each_tone_has_its_colour(void)
{
    rc3ds_screen_log log = {0};
    rc3ds_screen_log_add(&log, RC3DS_LOG_GOOD, "MMMM");
    rc3ds_screen_log_draw(&log, &canvas);
    CHECK(shows_colour(RC3DS_BRAND_GOLD));
    CHECK(!shows_colour(RC3DS_BRAND_BLOOD));

    rc3ds_screen_log_add(&log, RC3DS_LOG_BAD, "MMMM");
    rc3ds_screen_log_draw(&log, &canvas);
    CHECK(shows_colour(RC3DS_BRAND_BLOOD));
}

static void every_line_fits_on_the_screen(void)
{
    rc3ds_screen_log log = {0};
    static uint8_t guarded[SCREEN_BYTES + 64];
    rc3ds_canvas small = {guarded, WIDTH, HEIGHT};
    memset(guarded, 0x5A, sizeof guarded);

    for (int index = 0; index < RC3DS_LOG_LINE_COUNT; index++)
        rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "%s",
                             "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW");
    rc3ds_screen_log_draw(&log, &small);

    int last_top = 50 + (RC3DS_LOG_LINE_COUNT - 1) * RC3DS_FONT_DETAIL.line_height;
    CHECK(last_top + RC3DS_FONT_DETAIL.line_height <= HEIGHT);
    for (size_t index = SCREEN_BYTES; index < sizeof guarded; index++)
        CHECK(guarded[index] == 0x5A);
}

int main(void)
{
    RUN(keeps_the_newest_lines_once_full);
    RUN(a_long_line_is_cut_to_its_capacity);
    RUN(draws_only_when_a_line_was_added);
    RUN(each_tone_has_its_colour);
    RUN(every_line_fits_on_the_screen);
    return check_failures == 0 ? 0 : 1;
}
