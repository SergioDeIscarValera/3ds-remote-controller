/* Stops the game in the middle of a frame, where the host put a jump to code that calls
   ctr_stop_here. The main thread waits there, so nothing changes until the host has read what
   it wants, lets the game go on or takes it to another frame.

   The host may stop the game in a function that the probe uses too, such as memcpy. What the
   probe does on the main thread is no part of the game, and never stops. */
#include "stops_ctr.h"

#include "clock_ctr.h"
#include "crash_ctr.h"
#include "metrics_ctr.h"
#include "recording_ctr.h"
#include "restart_ctr.h"
#include "threads_ctr.h"

#include <3ds.h>

#include <stdatomic.h>
#include <string.h>

#define WAIT_POLL_NS 500000LL
#define WAIT_POLLS_A_MS 2u

/* What ctr_stop_here and the code that called it push. */
typedef struct {
    u32 cpsr;
    u32 fpscr;
    u32 d0_to_d15[32];
    u32 r1_to_r12[12];
    u32 back;
    u32 r0;
    u32 lr;
} pushed_registers;

typedef struct {
    u32 r0_to_r12[13];
    u32 sp;
    u32 lr;
    u32 pc;
    u32 cpsr;
    u32 d0_to_d15[32];
    u32 fpscr;
} game_registers;

static struct {
    rc3ds_stops stops;
    rc3ds_pacer *pacer;
    bool (*ends)(void);
    game_registers registers;
    atomic_bool asked;
    atomic_bool stopped;
} state;

__attribute__((naked)) static void ctr_stop_here(void)
{
    __asm__ volatile("push {r1-r12, lr}\n"
                     "vpush {d0-d15}\n"
                     "mrs r1, cpsr\n"
                     "vmrs r2, fpscr\n"
                     "push {r1, r2}\n"
                     "mov r1, sp\n"
                     "mov r4, sp\n"
                     "bic sp, sp, #7\n"
                     "bl ctr_stop_pass\n"
                     "mov sp, r4\n"
                     "pop {r1, r2}\n"
                     "vmsr fpscr, r2\n"
                     "msr cpsr_fs, r1\n"
                     "vpop {d0-d15}\n"
                     "pop {r1-r12, pc}\n");
}

static void show(const pushed_registers *pushed)
{
    game_registers *shown = &state.registers;
    shown->r0_to_r12[0] = pushed->r0;
    memcpy(shown->r0_to_r12 + 1, pushed->r1_to_r12, sizeof pushed->r1_to_r12);
    shown->sp = (u32)(pushed + 1);
    shown->lr = pushed->lr;
    shown->pc = 0;
    shown->cpsr = pushed->cpsr;
    memcpy(shown->d0_to_d15, pushed->d0_to_d15, sizeof pushed->d0_to_d15);
    shown->fpscr = pushed->fpscr;
}

static void take_back(pushed_registers *pushed)
{
    const game_registers *shown = &state.registers;
    pushed->r0 = shown->r0_to_r12[0];
    memcpy(pushed->r1_to_r12, shown->r0_to_r12 + 1, sizeof pushed->r1_to_r12);
    pushed->lr = shown->lr;
    pushed->cpsr = shown->cpsr;
    memcpy(pushed->d0_to_d15, shown->d0_to_d15, sizeof pushed->d0_to_d15);
    pushed->fpscr = shown->fpscr;
}

/* Does not return when the host takes the game somewhere else. */
static void leave_if_asked(void)
{
    if (!ctr_recording_asked_to_go() && !ctr_restart_wanted())
        return;
    atomic_store(&state.stopped, false);
    ctr_recording_go_if_asked();
    ctr_restart_from_here();
}

static void wait(void)
{
    u64 since = ctr_clock_now();
    ctr_metrics_held();
    atomic_store(&state.stopped, true);
    while (atomic_load(&state.stopped) && atomic_load(&state.asked) && !state.ends()) {
        leave_if_asked();
        svcSleepThread(WAIT_POLL_NS);
    }
    atomic_store(&state.stopped, false);
    ctr_clock_skip(ctr_clock_now() - since);
}

__attribute__((used)) static void ctr_stop_pass(u32 place, pushed_registers *pushed)
{
    if (!atomic_load(&state.asked) || !ctr_on_the_main_thread() || !ctr_clock_in_the_game())
        return;
    ctr_clock_enter_probe();
    if (rc3ds_stops_pass(&state.stops, place)) {
        show(pushed);
        wait();
        take_back(pushed);
    }
    ctr_clock_leave_probe();
}

void ctr_stops_frame(uint32_t frame)
{
    if (rc3ds_stops_frame(&state.stops, frame) && atomic_load(&state.asked))
        rc3ds_pacer_pause(state.pacer);
}

bool ctr_main_thread_is_parked(void)
{
    return atomic_load(&state.stopped) || rc3ds_crash_happened(ctr_crash());
}

static bool is_held(void)
{
    rc3ds_pacer_status now = rc3ds_pacer_status_now(state.pacer);
    return now.held && now.to_run == 0;
}

static bool waits(void)
{
    return ctr_main_thread_is_parked() || is_held();
}

static bool asks_for_nothing(const rc3ds_stops_order *order)
{
    return order->legs == 0 && order->wanted == 0 && order->range_count == 0;
}

/* A game that runs reads its order, which can only be called off then. */
static rc3ds_stops_result set(void *context, const rc3ds_stops_order *order,
                              rc3ds_stops_set_response *response)
{
    (void)context;
    bool waiting = waits();
    if (!waiting && !asks_for_nothing(order))
        return RC3DS_STOPS_BUSY;
    if (waiting)
        rc3ds_stops_set(&state.stops, order);
    atomic_store(&state.asked, waiting);
    *response = (rc3ds_stops_set_response){
        .here = (uint32_t)ctr_stop_here,
        .registers = (uint32_t)&state.registers,
    };
    return RC3DS_STOPS_DONE;
}

static rc3ds_stops_status_response status(void *context, uint32_t wait_ms)
{
    (void)context;
    for (uint32_t polls = wait_ms * WAIT_POLLS_A_MS; polls > 0 && !waits(); polls--)
        svcSleepThread(WAIT_POLL_NS);
    bool stopped = atomic_load(&state.stopped);
    const rc3ds_stops *stops = &state.stops;
    return (rc3ds_stops_status_response){
        .stopped = stopped,
        .place = stops->here.place,
        .frame = stops->here.frame,
        .passes = stops->here.passes,
        .before_place = stops->before.place,
        .before_frame = stops->before.frame,
        .before_passes = stops->before.passes,
        .changed = stops->changed,
    };
}

static rc3ds_stops_result go_on(void *context)
{
    (void)context;
    return atomic_exchange(&state.stopped, false) ? RC3DS_STOPS_DONE : RC3DS_STOPS_NOT_STOPPED;
}

void ctr_stops_host_left(void)
{
    atomic_store(&state.asked, false);
    atomic_store(&state.stopped, false);
}

rc3ds_stops_port ctr_stops_port(rc3ds_pacer *pacer, bool (*ends)(void))
{
    state.pacer = pacer;
    state.ends = ends;
    return (rc3ds_stops_port){.set = set, .status = status, .go_on = go_on};
}
