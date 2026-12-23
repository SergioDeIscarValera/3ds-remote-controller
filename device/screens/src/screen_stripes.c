#include "rc3ds/screen_stripes.h"

#include "rc3ds/cache_lines.h"

#include <string.h>

typedef struct {
    rc3ds_screen_stripes *stripes;
    rc3ds_changed_stripes *changed;
    bool all;
    uint32_t index;
    uint8_t *to;
} stripes_walk;

static bool is_laid_out_like(const rc3ds_screen *screen, const rc3ds_screen *before)
{
    return screen->width == before->width && screen->height == before->height &&
           screen->format == before->format;
}

/* Tells what a stripe holds from what it held before. One whose lines are not whole, or that
   has padding, never holds the same twice. */
static uint64_t digest_of(const rc3ds_screen *stripe, uint64_t before)
{
    uint32_t size = rc3ds_screen_size(stripe);
    if (stripe->pitch != rc3ds_screen_column_size(stripe) || size % RC3DS_CACHE_LINE_SIZE != 0)
        return before + 1;
    return rc3ds_lines_digest(stripe->pixels, size);
}

/* Returns how many bytes of the screen it copied. */
static uint32_t take_screen(stripes_walk *walk, const rc3ds_screen *screen)
{
    const uint8_t *start = walk->to;
    rc3ds_screen stripe = *screen;
    for (uint32_t left = screen->width; left > 0; left -= stripe.width, walk->index++) {
        stripe.width = (uint16_t)(left < RC3DS_STRIPE_WIDTH ? left : RC3DS_STRIPE_WIDTH);
        uint64_t *known = &walk->stripes->digests[walk->index];
        uint64_t digest = digest_of(&stripe, *known);
        if (walk->all || digest != *known) {
            walk->changed->mask[walk->index / 8u] |= (uint8_t)(1u << walk->index % 8u);
            walk->to = rc3ds_screen_copy(walk->to, &stripe);
            *known = digest;
        }
        stripe.pixels += stripe.width * stripe.pitch;
    }
    return (uint32_t)(walk->to - start);
}

static uint32_t named(const uint64_t digests[RC3DS_MOST_STRIPES])
{
    _Static_assert(sizeof(uint64_t[RC3DS_MOST_STRIPES]) % RC3DS_CACHE_LINE_SIZE == 0,
                   "the digests fill whole lines");
    uint32_t name = (uint32_t)rc3ds_lines_digest(digests, sizeof(uint64_t[RC3DS_MOST_STRIPES]));
    return name == 0 ? 1 : name;
}

void rc3ds_screen_stripes_take(rc3ds_screen_stripes *stripes, const rc3ds_screens *shown,
                               uint32_t since, uint8_t *pixels, rc3ds_changed_stripes *changed)
{
    stripes_walk walk = {
        .stripes = stripes,
        .changed = changed,
        .all = since == 0 || since != stripes->picture ||
               !is_laid_out_like(&shown->top, &stripes->top) ||
               !is_laid_out_like(&shown->bottom, &stripes->bottom),
        .to = pixels,
    };
    *changed = (rc3ds_changed_stripes){0};
    changed->top_size = take_screen(&walk, &shown->top);
    changed->bottom_size = take_screen(&walk, &shown->bottom);
    changed->mask_size = (walk.index + 7u) / 8u;
    stripes->top = shown->top;
    stripes->bottom = shown->bottom;
    stripes->picture = named(stripes->digests);
}
