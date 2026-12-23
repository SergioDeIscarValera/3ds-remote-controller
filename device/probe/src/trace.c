#include "rc3ds/trace.h"

#include <stddef.h>

#define EVENT_SIZE ((uint32_t)sizeof(rc3ds_trace_event))

static bool see(rc3ds_trace *trace)
{
    bool changed = false;
    for (uint32_t index = 0; index < trace->watched_size; index++) {
        uint8_t now = trace->watched[index];
        changed = changed || now != trace->seen[index];
        trace->seen[index] = now;
    }
    return changed;
}

void rc3ds_trace_start(rc3ds_trace *trace, rc3ds_trace_event *events, uint32_t capacity)
{
    *trace = (rc3ds_trace){.events = events, .capacity = capacity, .wanted = true};
}

void rc3ds_trace_stop(rc3ds_trace *trace)
{
    trace->wanted = false;
}

void rc3ds_trace_watch(rc3ds_trace *trace, const uint8_t *watched, uint32_t size)
{
    trace->watched = watched;
    trace->watched_size = size;
    see(trace);
}

static void note_change(rc3ds_trace *trace, uint32_t tick)
{
    uint32_t content = (trace->watched_size + EVENT_SIZE - 1u) / EVENT_SIZE;
    if (trace->capacity - trace->count < 1u + content) {
        trace->lost += 1u + content;
        return;
    }
    trace->events[trace->count++] = (rc3ds_trace_event){tick, RC3DS_TRACE_CHANGE};
    uint8_t *to = (uint8_t *)&trace->events[trace->count];
    for (uint32_t index = 0; index < content * EVENT_SIZE; index++)
        to[index] = index < trace->watched_size ? trace->seen[index] : 0;
    trace->count += content;
}

void rc3ds_trace_note(rc3ds_trace *trace, uint32_t tick, uint32_t what)
{
    if (trace->watched_size > 0 && see(trace))
        note_change(trace, tick);
    if (trace->count == trace->capacity) {
        trace->lost++;
        return;
    }
    rc3ds_trace_event *event = &trace->events[trace->count++];
    event->tick = tick;
    event->what = what;
}

void rc3ds_trace_frame_starts(rc3ds_trace *trace, uint32_t tick)
{
    trace->in_a_frame = true;
    see(trace);
    if (trace->wanted)
        rc3ds_trace_note(trace, tick, RC3DS_TRACE_MAIN_LOOP | RC3DS_TRACE_LEFT);
}

void rc3ds_trace_frame_ends(rc3ds_trace *trace, uint32_t tick)
{
    if (rc3ds_trace_is_on(trace))
        rc3ds_trace_note(trace, tick, RC3DS_TRACE_MAIN_LOOP);
    trace->in_a_frame = false;
}

void rc3ds_trace_wait_begins(rc3ds_trace *trace, uint32_t tick)
{
    if (rc3ds_trace_is_on(trace))
        rc3ds_trace_note(trace, tick, RC3DS_TRACE_WAIT);
}

void rc3ds_trace_wait_ends(rc3ds_trace *trace, uint32_t tick)
{
    if (rc3ds_trace_is_on(trace))
        rc3ds_trace_note(trace, tick, RC3DS_TRACE_WAIT | RC3DS_TRACE_LEFT);
}

/* The stack grows down: a call with its stack below that of a later one is over. */
static void forget_below(rc3ds_trace_calls *calls, uint32_t stack)
{
    while (calls->depth > 0 && calls->calls[calls->depth - 1].stack < stack)
        calls->depth--;
}

bool rc3ds_trace_calls_push(rc3ds_trace_calls *calls, const rc3ds_trace_call *call)
{
    forget_below(calls, call->stack);
    if (calls->depth == RC3DS_TRACE_DEPTH)
        return false;
    rc3ds_trace_call *top = &calls->calls[calls->depth++];
    top->function = call->function;
    top->back = call->back;
    top->stack = call->stack;
    return true;
}

const rc3ds_trace_call *rc3ds_trace_calls_pop(rc3ds_trace_calls *calls, uint32_t stack)
{
    forget_below(calls, stack);
    if (calls->depth == 0 || calls->calls[calls->depth - 1].stack != stack)
        return NULL;
    return &calls->calls[--calls->depth];
}

void rc3ds_trace_hook_costs(const rc3ds_trace *trace, uint32_t *inside, uint32_t *outside)
{
    *inside = UINT32_MAX;
    *outside = UINT32_MAX;
    for (uint32_t index = 1; index < trace->count; index++) {
        const rc3ds_trace_event *event = &trace->events[index];
        uint32_t *least = (event->what & RC3DS_TRACE_LEFT) != 0 ? inside : outside;
        uint32_t ticks = event->tick - trace->events[index - 1].tick;
        if (ticks < *least)
            *least = ticks;
    }
}
