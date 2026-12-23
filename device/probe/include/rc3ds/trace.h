#ifndef RC3DS_TRACE_H
#define RC3DS_TRACE_H

#include "rc3ds/messages.h"

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_TRACE_DEPTH 256u
#define RC3DS_TRACE_LEFT 0x80000000u
#define RC3DS_TRACE_MAIN_LOOP 0u
#define RC3DS_TRACE_WAIT 0x7FFFFFFFu
#define RC3DS_TRACE_CHANGE 0x7FFFFFFEu
#define RC3DS_TRACE_FIRST_MARK 0x40000000u
#define RC3DS_TRACE_WATCHED_MOST 256u

/* What the game's main thread enters and leaves, in the order it does. Only that thread
   may use it. */
typedef struct {
    rc3ds_trace_event *events;
    uint32_t capacity;
    uint32_t count;
    uint32_t lost;
    bool wanted;
    bool in_a_frame;
    const uint8_t *watched;
    uint32_t watched_size;
    uint8_t seen[RC3DS_TRACE_WATCHED_MOST];
} rc3ds_trace;

typedef struct {
    uint32_t function;
    uint32_t back;
    uint32_t stack;
} rc3ds_trace_call;

/* The calls whose return address is the trace's, with the one that the game had there.
   They belong to what is on the game's stack: when it goes back in time they go too. */
typedef struct {
    uint32_t depth;
    rc3ds_trace_call calls[RC3DS_TRACE_DEPTH];
} rc3ds_trace_calls;

/* Notes events from the next frame on. */
void rc3ds_trace_start(rc3ds_trace *trace, rc3ds_trace_event *events, uint32_t capacity);

/* Looks at size bytes, at most RC3DS_TRACE_WATCHED_MOST, before each event, and notes their
   content when it is another than at the event before. What changes between frames is not
   noted. */
void rc3ds_trace_watch(rc3ds_trace *trace, const uint8_t *watched, uint32_t size);

void rc3ds_trace_stop(rc3ds_trace *trace);

void rc3ds_trace_frame_starts(rc3ds_trace *trace, uint32_t tick);
void rc3ds_trace_frame_ends(rc3ds_trace *trace, uint32_t tick);

static inline bool rc3ds_trace_is_on(const rc3ds_trace *trace)
{
    return trace->wanted && trace->in_a_frame;
}

void rc3ds_trace_note(rc3ds_trace *trace, uint32_t tick, uint32_t what);

/* The main thread waits for the GPU, the display or the system. Between frames it is the
   main loop that waits, which is no part of them. */
void rc3ds_trace_wait_begins(rc3ds_trace *trace, uint32_t tick);
void rc3ds_trace_wait_ends(rc3ds_trace *trace, uint32_t tick);

/* Remembers a call whose return address becomes the trace's. false when there is no place
   for it: it must return to where it would. */
bool rc3ds_trace_calls_push(rc3ds_trace_calls *calls, const rc3ds_trace_call *call);

/* The call that returned with its stack pointer at stack, or NULL. Those that a longjmp
   left before it are forgotten. */
const rc3ds_trace_call *rc3ds_trace_calls_pop(rc3ds_trace_calls *calls, uint32_t stack);

/* What a hook costs, from a trace of a function that does nothing and is called again and
   again: the least time between a call's two events, and between two calls. */
void rc3ds_trace_hook_costs(const rc3ds_trace *trace, uint32_t *inside, uint32_t *outside);

#endif
