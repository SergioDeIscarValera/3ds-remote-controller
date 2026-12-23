#include "game_trace.h"

#include "rc3ds/trace.h"

#define ENTER 0x00170000u
#define TICKS_BETWEEN 100u
#define HOOK_INSIDE 10u
#define HOOK_OUTSIDE 20u
#define MOST_ROOM (1u << 18)

static struct {
    const rc3ds_live_port *live;
    rc3ds_trace trace;
    uint32_t events;
    uint32_t room;
    uint32_t tick;
} game;

static rc3ds_profile_result start(void *context, uint32_t room,
                                  rc3ds_profile_start_response *started)
{
    (void)context;
    if (room > MOST_ROOM)
        room = MOST_ROOM;
    if (room > game.room) {
        uint32_t taken = game.live->reserve(game.live->context, room);
        if (taken == 0)
            return RC3DS_PROFILE_NO_ROOM;
        game.events = taken;
        game.room = room;
    }
    const void *events = game.live->reach(game.live->context, game.events, game.room);
    uint32_t capacity = game.room / (uint32_t)sizeof(rc3ds_trace_event);
    rc3ds_trace_start(&game.trace, (rc3ds_trace_event *)(uintptr_t)events, capacity);
    *started = (rc3ds_profile_start_response){
        .enter = ENTER,
        .events = game.events,
        .capacity = capacity,
        .hook_inside = HOOK_INSIDE,
        .hook_outside = HOOK_OUTSIDE,
    };
    return RC3DS_PROFILE_DONE;
}

static rc3ds_profile_result stop(void *context, rc3ds_profile_stop_response *stopped)
{
    (void)context;
    rc3ds_trace_stop(&game.trace);
    *stopped = (rc3ds_profile_stop_response){.count = game.trace.count, .lost = game.trace.lost};
    return RC3DS_PROFILE_DONE;
}

rc3ds_profile_port game_trace_open(const rc3ds_live_port *live)
{
    game.live = live;
    return (rc3ds_profile_port){.start = start, .stop = stop};
}

static uint32_t after(uint32_t ticks)
{
    game.tick += ticks;
    return game.tick;
}

static void call_inner(void)
{
    rc3ds_trace_note(&game.trace, after(TICKS_BETWEEN), GAME_TRACE_INNER);
    rc3ds_trace_note(&game.trace, after(GAME_TRACE_INNER_TICKS),
                     GAME_TRACE_INNER | RC3DS_TRACE_LEFT);
}

void game_trace_frame(void)
{
    rc3ds_trace_frame_starts(&game.trace, after(TICKS_BETWEEN));
    if (rc3ds_trace_is_on(&game.trace)) {
        rc3ds_trace_note(&game.trace, after(TICKS_BETWEEN), GAME_TRACE_OUTER);
        call_inner();
        call_inner();
        rc3ds_trace_wait_begins(&game.trace, after(TICKS_BETWEEN));
        rc3ds_trace_wait_ends(&game.trace, after(GAME_TRACE_WAIT_TICKS));
        rc3ds_trace_note(&game.trace, after(TICKS_BETWEEN), GAME_TRACE_OUTER | RC3DS_TRACE_LEFT);
    }
    rc3ds_trace_frame_ends(&game.trace, after(TICKS_BETWEEN));
}
