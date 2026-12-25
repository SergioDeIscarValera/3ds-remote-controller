#include "burst_ctr.h"

#include "clock_ctr.h"
#include "rc3ds/ctr_screens.h"
#include "room_ctr.h"
#include "screens_ctr.h"

#include <3ds.h>

#include <stdatomic.h>

/* Its thread has none of what libctru gives the game's: the game's heap, which may go back in
   time, must not hold its stack. */
#define STACK_SIZE 0x2000u
#define LOWEST_PRIORITY 0x3F
#define DEFAULT_CORE (-2)
#define US_PER_SECOND 1000000u
#define PAGE_MASK 0xFFFu
/* Leaves the game half of what its heap has not reached. */
#define GAMES_SHARE 2u

static struct {
    const rc3ds_endpoint *endpoint;
    int hurried_priority;
    uint8_t *room;
    uint32_t capacity;
    gfxScreen_t screen;
    rc3ds_screen kind;
    rc3ds_burst_plan plan;
    u64 began;
    Handle thread;
    LightEvent presented;
    atomic_bool under_way;
    atomic_bool done;
} burst;

static uint64_t us_since_it_began(u64 tick)
{
    return tick > burst.began ? (tick - burst.began) * US_PER_SECOND / SYSCLOCK_ARM11 : 0;
}

void ctr_burst_picture_presented(unsigned screen)
{
    if (atomic_load(&burst.under_way) && screen == (unsigned)burst.screen)
        LightEvent_Signal(&burst.presented);
}

static uint8_t *pixels(void)
{
    return burst.room + STACK_SIZE;
}

static bool of_that_kind(const rc3ds_screen *picture)
{
    return picture->format == burst.kind.format && picture->width == burst.kind.width;
}

static void copy_what_is_presented(void)
{
    ctr_presented_picture presented;
    rc3ds_screen picture;
    uint32_t count = ctr_screens_presented(burst.screen, &presented);

    if (!rc3ds_burst_plan_wants(&burst.plan, rc3ds_endpoint_heard(burst.endpoint),
                                us_since_it_began(ctr_clock_now())))
        return;
    if (!rc3ds_look_at_framebuffer(&presented.framebuffer, burst.screen, &picture) ||
        !of_that_kind(&picture))
        return;
    rc3ds_screen_copy(pixels() + burst.plan.kept * rc3ds_screen_size(&burst.kind), &picture);

    ctr_presented_picture newer;
    if (ctr_screens_presented(burst.screen, &newer) == count) {
        rc3ds_burst_plan_keep(&burst.plan, count, us_since_it_began(presented.at));
        return;
    }
    rc3ds_burst_plan_lose(&burst.plan);
    if (rc3ds_burst_plan_hurries(&burst.plan))
        svcSetThreadPriority(CUR_THREAD_HANDLE, burst.hurried_priority);
}

static void take_pictures(void *argument)
{
    (void)argument;
    while (atomic_load(&burst.under_way) && !rc3ds_burst_plan_done(&burst.plan)) {
        LightEvent_Wait(&burst.presented);
        if (atomic_load(&burst.under_way))
            copy_what_is_presented();
    }
    atomic_store(&burst.done, true);
    svcExitThread();
}

/* In whole pages. */
static uint32_t share_of(uint32_t left, uint32_t wanted)
{
    uint32_t most = left / GAMES_SHARE;
    return wanted < most ? (wanted + PAGE_MASK) & ~PAGE_MASK : most & ~PAGE_MASK;
}

static void make_room_for(uint32_t wanted)
{
    uint32_t left = ctr_room_left();
    uint32_t size = share_of(left + burst.capacity, wanted);
    uint8_t *larger = NULL;
    if (size > burst.capacity)
        larger = ctr_room_extend(burst.room, size - burst.capacity);
    if (larger == NULL) {
        size = share_of(left, wanted);
        larger = size > burst.capacity ? ctr_room_take(size) : NULL;
    }
    if (larger == NULL)
        return;
    burst.room = larger;
    burst.capacity = size;
}

/* How many pictures there is room for, if fewer than those. */
static uint16_t fitting(uint16_t pictures)
{
    uint32_t size = rc3ds_screen_size(&burst.kind);
    make_room_for(STACK_SIZE + pictures * size);
    uint32_t fit = burst.capacity > STACK_SIZE ? (burst.capacity - STACK_SIZE) / size : 0;
    return fit < pictures ? (uint16_t)fit : pictures;
}

static const char *begin(void *context, const rc3ds_burst_request *order)
{
    (void)context;
    ctr_presented_picture presented;
    burst.screen = order->screen == RC3DS_SCREEN_TOP ? GFX_TOP : GFX_BOTTOM;
    if (ctr_screens_presented(burst.screen, &presented) == 0 ||
        !rc3ds_look_at_framebuffer(&presented.framebuffer, burst.screen, &burst.kind))
        return "the game has presented nothing on that screen yet";
    rc3ds_burst_request taken = *order;
    taken.pictures = fitting(order->pictures);
    if (taken.pictures == 0)
        return "the game's heap leaves no room for a picture";

    burst.began = ctr_clock_now();
    rc3ds_burst_plan_begin(&burst.plan, &taken, rc3ds_endpoint_heard(burst.endpoint), 0);
    LightEvent_Init(&burst.presented, RESET_ONESHOT);
    atomic_store(&burst.done, false);
    atomic_store(&burst.under_way, true);
    if (R_FAILED(svcCreateThread(&burst.thread, take_pictures, 0, (u32 *)(burst.room + STACK_SIZE),
                                 LOWEST_PRIORITY, DEFAULT_CORE))) {
        atomic_store(&burst.under_way, false);
        return "the game has as many threads as the system allows";
    }
    return NULL;
}

static bool done(void *context)
{
    (void)context;
    return atomic_load(&burst.done);
}

void ctr_burst_close(void)
{
    if (!atomic_exchange(&burst.under_way, false))
        return;
    svcSetThreadPriority(burst.thread, burst.hurried_priority);
    LightEvent_Signal(&burst.presented);
    svcWaitSynchronization(burst.thread, U64_MAX);
    svcCloseHandle(burst.thread);
}

static rc3ds_burst_pictures end(void *context)
{
    (void)context;
    ctr_burst_close();
    return (rc3ds_burst_pictures){.pixels = pixels(), .screen = burst.kind, .plan = &burst.plan};
}

rc3ds_burst_port ctr_burst_port(const rc3ds_endpoint *endpoint, int hurried_priority)
{
    burst.endpoint = endpoint;
    burst.hurried_priority = hurried_priority;
    return (rc3ds_burst_port){.begin = begin, .done = done, .end = end};
}
