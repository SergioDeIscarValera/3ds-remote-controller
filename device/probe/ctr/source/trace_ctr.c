/* Notes when the main thread enters and leaves the functions that the host hooked.

   The code that a hook runs may be called from any function, with what it was given still in
   the registers. So it uses none of the floating point ones, which the Makefile sees to in
   trace.c, and calls nothing that may be hooked itself. */
#include "trace_ctr.h"

#include "crash_ctr.h"
#include "frame_job_ctr.h"
#include "rc3ds/trace.h"
#include "room_ctr.h"
#include "traced_calls_ctr.h"

#include <3ds.h>

#define PAGE_SIZE 0x1000u
#define PAGE_MASK (PAGE_SIZE - 1u)
#define FRAME_TIMEOUT_NS 1000000000LL
#define CALLS_TO_MEASURE 64u
#define GAMES_SHARE 2u
#define RUNS_IN_A_HOOK __attribute__((used, target("general-regs-only")))

static struct {
    rc3ds_trace trace;
    rc3ds_trace_event *events;
    uint32_t capacity;
    const void *main_thread;
    uint32_t hook_inside;
    uint32_t hook_outside;
} state;

void ctr_trace_leave(void);
void ctr_trace_call_nothing(void);

static inline u32 ticks(void)
{
    register u32 low __asm__("r0");
    __asm__ volatile("svc 0x28" : "=r"(low) : : "r1", "r2", "r3", "ip");
    return low;
}

/* Returns the address that the function must return to. */
RUNS_IN_A_HOOK u32 ctr_trace_enter(u32 function, u32 back, u32 stack)
{
    if (!rc3ds_trace_is_on(&state.trace) || getThreadLocalStorage() != state.main_thread)
        return back;
    rc3ds_trace_call call = {.function = function, .back = back, .stack = stack};
    if (!rc3ds_trace_calls_push(&ctr_traced_calls, &call)) {
        state.trace.lost++;
        return back;
    }
    rc3ds_trace_note(&state.trace, ticks(), function);
    return (u32)ctr_trace_leave;
}

/* A place in a function that the host marked. */
RUNS_IN_A_HOOK void ctr_trace_mark(u32 number)
{
    if (rc3ds_trace_is_on(&state.trace) && getThreadLocalStorage() == state.main_thread)
        rc3ds_trace_note(&state.trace, ticks(), number);
}

RUNS_IN_A_HOOK u32 ctr_trace_left(u32 stack)
{
    u32 now = ticks();
    const rc3ds_trace_call *call = rc3ds_trace_calls_pop(&ctr_traced_calls, stack);
    if (call == NULL)
        svcBreak(USERBREAK_PANIC);
    if (rc3ds_trace_is_on(&state.trace))
        rc3ds_trace_note(&state.trace, now, call->function | RC3DS_TRACE_LEFT);
    return call->back;
}

/* Where the functions traced return to, with their result in the registers. */
__attribute__((naked)) void ctr_trace_leave(void)
{
    __asm__ volatile("push {r0-r3}\n"
                     "add r0, sp, #16\n"
                     "bl ctr_trace_left\n"
                     "mov lr, r0\n"
                     "pop {r0-r3}\n"
                     "bx lr\n");
}

/* A function that does nothing, hooked as the host hooks the game's. */
__attribute__((naked, noinline)) void ctr_trace_call_nothing(void)
{
    __asm__ volatile("b 1f\n"
                     "0: bx lr\n"
                     "1: ldr pc, [pc, #-4]\n"
                     ".word 2f\n"
                     "2: push {r0-r3, ip, lr}\n"
                     "ldr r0, 3f\n"
                     "mov r1, lr\n"
                     "add r2, sp, #24\n"
                     "ldr ip, 4f\n"
                     "blx ip\n"
                     "str r0, [sp, #20]\n"
                     "pop {r0-r3, ip, lr}\n"
                     "nop\n"
                     "ldr pc, [pc, #-4]\n"
                     ".word 0b\n"
                     "3: .word 1\n"
                     "4: .word ctr_trace_enter\n");
}

static void measure_the_hooks(void)
{
    rc3ds_trace_start(&state.trace, state.events, state.capacity);
    rc3ds_trace_frame_starts(&state.trace, ticks());
    for (uint32_t count = 0; count < CALLS_TO_MEASURE; count++)
        ctr_trace_call_nothing();
    rc3ds_trace_frame_ends(&state.trace, ticks());
    rc3ds_trace_hook_costs(&state.trace, &state.hook_inside, &state.hook_outside);
}

static void start_trace(void *context)
{
    const rc3ds_profile_order *order = context;
    state.main_thread = getThreadLocalStorage();
    measure_the_hooks();
    rc3ds_trace_start(&state.trace, state.events, state.capacity);
    rc3ds_trace_watch(&state.trace, order->watched, order->watched_size);
}

static void stop_trace(void *context)
{
    (void)context;
    rc3ds_trace_stop(&state.trace);
}

/* What was taken before stays, since the probe gives no memory back. */
static bool take_room(uint32_t wanted)
{
    uint32_t most = ctr_room_left() / GAMES_SHARE;
    uint32_t size = (wanted < most ? wanted : most) & ~PAGE_MASK;
    if (size / sizeof *state.events > state.capacity) {
        rc3ds_trace_event *events = ctr_room_take(size);
        if (events != NULL) {
            state.events = events;
            state.capacity = size / sizeof *events;
        }
    }
    return state.capacity > 0;
}

static rc3ds_profile_result start(void *context, const rc3ds_profile_order *order,
                                  rc3ds_profile_start_response *started)
{
    (void)context;
    if (!take_room(order->room))
        return RC3DS_PROFILE_NO_ROOM;
    if (!ctr_frame_job_run(start_trace, (void *)order, FRAME_TIMEOUT_NS))
        return RC3DS_PROFILE_NO_FRAME;
    *started = (rc3ds_profile_start_response){
        .enter = (uint32_t)ctr_trace_enter,
        .events = (uint32_t)state.events,
        .capacity = state.capacity,
        .hook_inside = state.hook_inside,
        .hook_outside = state.hook_outside,
        .mark = (uint32_t)ctr_trace_mark,
    };
    return RC3DS_PROFILE_DONE;
}

/* A game that crashed notes nothing more, and reaches no other frame. */
static rc3ds_profile_result stop(void *context, rc3ds_profile_stop_response *stopped)
{
    (void)context;
    if (rc3ds_crash_happened(ctr_crash()))
        stop_trace(NULL);
    else if (!ctr_frame_job_run(stop_trace, NULL, FRAME_TIMEOUT_NS))
        return RC3DS_PROFILE_NO_FRAME;
    *stopped = (rc3ds_profile_stop_response){
        .count = state.trace.count,
        .lost = state.trace.lost,
    };
    return RC3DS_PROFILE_DONE;
}

rc3ds_profile_port ctr_profile_port(void)
{
    return (rc3ds_profile_port){.start = start, .stop = stop};
}

void ctr_trace_frame_ends(void)
{
    rc3ds_trace_frame_ends(&state.trace, ticks());
}

void ctr_trace_frame_starts(void)
{
    rc3ds_trace_frame_starts(&state.trace, ticks());
}

void ctr_trace_wait_begins(void)
{
    rc3ds_trace_wait_begins(&state.trace, ticks());
}

void ctr_trace_wait_ends(void)
{
    rc3ds_trace_wait_ends(&state.trace, ticks());
}
