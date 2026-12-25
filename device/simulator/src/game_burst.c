#include "game_burst.h"

#include "test_screens.h"

#include <stdlib.h>

#define ROOM_FOR 40u

static struct {
    const rc3ds_endpoint *endpoint;
    rc3ds_burst_request order;
    bool ordered;
    bool begun;
    rc3ds_burst_plan plan;
    rc3ds_screen kind;
    uint8_t *pixels;
} burst;

static const rc3ds_screen *wanted_of(const rc3ds_screens *shown)
{
    return burst.order.screen == RC3DS_SCREEN_TOP ? &shown->top : &shown->bottom;
}

static void learn_the_kind(void *context, const rc3ds_screens *shown)
{
    (void)context;
    burst.kind = *wanted_of(shown);
}

static void copy(void *context, const rc3ds_screens *shown)
{
    (void)context;
    rc3ds_screen_copy(burst.pixels + (size_t)burst.plan.kept * rc3ds_screen_size(&burst.kind),
                      wanted_of(shown));
}

static const char *begin(void *context, const rc3ds_burst_request *order)
{
    (void)context;
    burst.order = *order;
    if (burst.order.pictures > ROOM_FOR)
        burst.order.pictures = ROOM_FOR;
    test_screens_show(NULL, learn_the_kind, NULL);
    free(burst.pixels);
    burst.pixels = malloc((size_t)burst.order.pictures * rc3ds_screen_size(&burst.kind));
    burst.ordered = true;
    burst.begun = false;
    burst.plan = (rc3ds_burst_plan){0};
    return burst.pixels != NULL ? NULL : "the game's heap leaves no room for a picture";
}

void game_burst_presented(uint32_t frames, uint64_t now_us)
{
    if (!burst.ordered)
        return;
    uint32_t heard = rc3ds_endpoint_heard(burst.endpoint);
    if (!burst.begun)
        rc3ds_burst_plan_begin(&burst.plan, &burst.order, heard, now_us);
    burst.begun = true;
    if (!rc3ds_burst_plan_wants(&burst.plan, heard, now_us))
        return;
    test_screens_show(&frames, copy, NULL);
    rc3ds_burst_plan_keep(&burst.plan, frames, now_us);
}

static bool done(void *context)
{
    (void)context;
    return burst.begun && rc3ds_burst_plan_done(&burst.plan);
}

static rc3ds_burst_pictures end(void *context)
{
    (void)context;
    burst.ordered = false;
    return (rc3ds_burst_pictures){burst.pixels, burst.kind, &burst.plan};
}

rc3ds_burst_port game_burst_open(const rc3ds_endpoint *endpoint)
{
    burst.endpoint = endpoint;
    return (rc3ds_burst_port){.begin = begin, .done = done, .end = end};
}
