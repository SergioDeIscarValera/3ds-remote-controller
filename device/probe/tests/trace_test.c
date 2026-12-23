#include "check.h"
#include "rc3ds/trace.h"

#include <string.h>

enum { UPDATE = 1, DRAW = 2, TOP = 0x1000 };

static rc3ds_trace trace;
static rc3ds_trace_event events[8];
static rc3ds_trace_calls calls;

static void start(uint32_t capacity)
{
    memset(events, 0, sizeof events);
    memset(&calls, 0, sizeof calls);
    memset(&trace, 0, sizeof trace);
    rc3ds_trace_start(&trace, events, capacity);
}

static bool noted(uint32_t index, uint32_t tick, uint32_t what)
{
    return index < trace.count && events[index].tick == tick && events[index].what == what;
}

static bool push(uint32_t function, uint32_t back, uint32_t stack)
{
    return rc3ds_trace_calls_push(
        &calls, &(rc3ds_trace_call){.function = function, .back = back, .stack = stack});
}

static bool pops(uint32_t stack, uint32_t function, uint32_t back)
{
    const rc3ds_trace_call *call = rc3ds_trace_calls_pop(&calls, stack);
    return call != NULL && call->function == function && call->back == back;
}

static void it_notes_what_happens_in_frames_only(void)
{
    start(8);
    CHECK(!rc3ds_trace_is_on(&trace));
    rc3ds_trace_frame_ends(&trace, 5);

    rc3ds_trace_frame_starts(&trace, 10);
    CHECK(rc3ds_trace_is_on(&trace));
    rc3ds_trace_note(&trace, 11, UPDATE);
    rc3ds_trace_note(&trace, 13, UPDATE | RC3DS_TRACE_LEFT);
    rc3ds_trace_frame_ends(&trace, 20);

    CHECK(!rc3ds_trace_is_on(&trace));
    CHECK(trace.count == 4 && trace.lost == 0);
    CHECK(noted(0, 10, RC3DS_TRACE_MAIN_LOOP | RC3DS_TRACE_LEFT));
    CHECK(noted(1, 11, UPDATE) && noted(2, 13, UPDATE | RC3DS_TRACE_LEFT));
    CHECK(noted(3, 20, RC3DS_TRACE_MAIN_LOOP));
}

static void it_notes_the_waits_of_a_frame(void)
{
    start(8);
    rc3ds_trace_wait_begins(&trace, 1);
    rc3ds_trace_wait_ends(&trace, 2);
    rc3ds_trace_frame_starts(&trace, 3);
    rc3ds_trace_wait_begins(&trace, 5);
    rc3ds_trace_wait_ends(&trace, 9);

    CHECK(trace.count == 3);
    CHECK(noted(1, 5, RC3DS_TRACE_WAIT) && noted(2, 9, RC3DS_TRACE_WAIT | RC3DS_TRACE_LEFT));
}

static void it_notes_what_the_watched_memory_becomes_and_when(void)
{
    uint8_t watched[12] = "before";
    start(8);
    rc3ds_trace_watch(&trace, watched, sizeof watched);
    memcpy(watched, "since", 5);
    rc3ds_trace_frame_starts(&trace, 1);
    rc3ds_trace_note(&trace, 2, UPDATE);
    memcpy(watched, "after a call", sizeof watched);
    rc3ds_trace_note(&trace, 4, UPDATE | RC3DS_TRACE_LEFT);
    rc3ds_trace_note(&trace, 5, DRAW);

    CHECK(trace.count == 7);
    CHECK(noted(1, 2, UPDATE) && noted(2, 4, RC3DS_TRACE_CHANGE));
    CHECK(memcmp(&events[3], "after a call\0\0\0", 16) == 0);
    CHECK(noted(5, 4, UPDATE | RC3DS_TRACE_LEFT) && noted(6, 5, DRAW));
}

static void a_change_that_finds_no_room_is_lost_whole(void)
{
    uint8_t watched[12] = "before";
    start(3);
    rc3ds_trace_watch(&trace, watched, sizeof watched);
    rc3ds_trace_frame_starts(&trace, 1);
    watched[0] = 'B';
    rc3ds_trace_note(&trace, 2, UPDATE);
    rc3ds_trace_note(&trace, 3, UPDATE | RC3DS_TRACE_LEFT);

    CHECK(trace.count == 3 && trace.lost == 3);
    CHECK(noted(1, 2, UPDATE) && noted(2, 3, UPDATE | RC3DS_TRACE_LEFT));
}

static void a_stopped_trace_keeps_its_events_and_notes_no_more(void)
{
    start(8);
    rc3ds_trace_frame_starts(&trace, 1);
    rc3ds_trace_frame_ends(&trace, 2);

    rc3ds_trace_stop(&trace);
    rc3ds_trace_frame_starts(&trace, 3);

    CHECK(!rc3ds_trace_is_on(&trace));
    rc3ds_trace_frame_ends(&trace, 4);
    CHECK(trace.count == 2);
}

static void it_counts_the_events_that_find_no_place(void)
{
    start(2);
    rc3ds_trace_frame_starts(&trace, 1);
    rc3ds_trace_note(&trace, 2, UPDATE);
    rc3ds_trace_note(&trace, 3, UPDATE | RC3DS_TRACE_LEFT);
    rc3ds_trace_frame_ends(&trace, 4);

    CHECK(trace.count == 2 && trace.lost == 2);
    CHECK(noted(1, 2, UPDATE));
}

static void every_call_returns_to_where_it_came_from(void)
{
    start(8);
    CHECK(push(UPDATE, 0x100, TOP) && push(DRAW, 0x200, TOP - 16));

    CHECK(pops(TOP - 16, DRAW, 0x200));
    CHECK(pops(TOP, UPDATE, 0x100));
    CHECK(rc3ds_trace_calls_pop(&calls, TOP) == NULL);
}

static void a_function_that_ends_in_a_jump_to_another_returns_after_it(void)
{
    uint32_t traces_own = 0x900;
    start(8);
    CHECK(push(UPDATE, 0x100, TOP) && push(DRAW, traces_own, TOP));

    CHECK(pops(TOP, DRAW, traces_own));
    CHECK(pops(TOP, UPDATE, 0x100));
}

static void calls_that_a_longjmp_left_are_forgotten(void)
{
    start(8);
    push(UPDATE, 0x100, TOP);
    push(DRAW, 0x200, TOP - 32);
    push(DRAW, 0x300, TOP - 64);
    CHECK(pops(TOP, UPDATE, 0x100));

    push(UPDATE, 0x100, TOP);
    push(DRAW, 0x200, TOP - 32);
    CHECK(push(DRAW, 0x400, TOP - 16) && calls.depth == 2);
    CHECK(pops(TOP - 16, DRAW, 0x400));
}

static void calls_deeper_than_it_holds_are_not_taken(void)
{
    start(8);
    for (uint32_t depth = 0; depth < RC3DS_TRACE_DEPTH; depth++)
        CHECK(push(UPDATE, depth, TOP - depth));

    CHECK(!push(DRAW, 0x200, TOP - RC3DS_TRACE_DEPTH));
    CHECK(rc3ds_trace_calls_pop(&calls, TOP - RC3DS_TRACE_DEPTH) == NULL);
    CHECK(pops(TOP - RC3DS_TRACE_DEPTH + 1, UPDATE, RC3DS_TRACE_DEPTH - 1));
}

static void a_hook_costs_what_the_quickest_calls_took(void)
{
    static const uint32_t ticks[] = {0xFFFFFFF0u, 0xFFFFFFF9u, 0x9u, 0x10u, 0x18u, 0x30u};
    uint32_t inside;
    uint32_t outside;
    start(8);
    for (uint32_t index = 0; index < 6; index++)
        rc3ds_trace_note(&trace, ticks[index], index % 2 == 0 ? UPDATE : UPDATE | RC3DS_TRACE_LEFT);

    rc3ds_trace_hook_costs(&trace, &inside, &outside);

    CHECK(inside == 7 && outside == 8);
}

int main(void)
{
    RUN(it_notes_what_happens_in_frames_only);
    RUN(it_notes_the_waits_of_a_frame);
    RUN(it_notes_what_the_watched_memory_becomes_and_when);
    RUN(a_change_that_finds_no_room_is_lost_whole);
    RUN(a_stopped_trace_keeps_its_events_and_notes_no_more);
    RUN(it_counts_the_events_that_find_no_place);
    RUN(every_call_returns_to_where_it_came_from);
    RUN(a_function_that_ends_in_a_jump_to_another_returns_after_it);
    RUN(calls_that_a_longjmp_left_are_forgotten);
    RUN(calls_deeper_than_it_holds_are_not_taken);
    RUN(a_hook_costs_what_the_quickest_calls_took);
    return check_failures == 0 ? 0 : 1;
}
