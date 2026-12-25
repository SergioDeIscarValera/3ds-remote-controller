#include "rc3ds/pacer.h"

void rc3ds_pacer_init(rc3ds_pacer *pacer)
{
    atomic_init(&pacer->to_run, RC3DS_PACER_FREE);
    atomic_init(&pacer->started, 0);
    atomic_init(&pacer->held, false);
    atomic_init(&pacer->hurries, false);
}

/* Takes one frame from to_run; false when none is left. */
static bool take_a_frame(rc3ds_pacer *pacer)
{
    uint_least32_t left = atomic_load(&pacer->to_run);
    do {
        if (left == RC3DS_PACER_FREE)
            return true;
        if (left == 0)
            return false;
    } while (!atomic_compare_exchange_weak(&pacer->to_run, &left, left - 1));
    return true;
}

bool rc3ds_pacer_frame(rc3ds_pacer *pacer)
{
    atomic_fetch_add(&pacer->started, 1);
    if (take_a_frame(pacer))
        return false;
    atomic_store(&pacer->held, true);
    return true;
}

/* held drops before the frame is taken, so a reader that sees to_run spent and
   the game still held knows the hold is a later one. */
bool rc3ds_pacer_holding(rc3ds_pacer *pacer)
{
    atomic_store(&pacer->held, false);
    if (take_a_frame(pacer))
        return false;
    atomic_store(&pacer->held, true);
    return true;
}

static void order(rc3ds_pacer *pacer, uint32_t to_run, bool hurries)
{
    atomic_store(&pacer->hurries, hurries);
    atomic_store(&pacer->to_run, to_run);
}

void rc3ds_pacer_run(rc3ds_pacer *pacer)
{
    order(pacer, RC3DS_PACER_FREE, false);
}

void rc3ds_pacer_pause(rc3ds_pacer *pacer)
{
    order(pacer, 0, false);
}

void rc3ds_pacer_step(rc3ds_pacer *pacer, uint32_t frames)
{
    order(pacer, frames, false);
}

void rc3ds_pacer_hurry(rc3ds_pacer *pacer, uint32_t frames)
{
    order(pacer, frames, true);
}

bool rc3ds_pacer_hurries(rc3ds_pacer *pacer)
{
    return atomic_load(&pacer->hurries);
}

bool rc3ds_pacer_ends_a_step(rc3ds_pacer *pacer)
{
    uint32_t to_run = atomic_load(&pacer->to_run);
    return to_run != 0 && to_run <= RC3DS_PACER_SHORT_STEP;
}

uint32_t rc3ds_pacer_started(rc3ds_pacer *pacer)
{
    return atomic_load(&pacer->started);
}

void rc3ds_pacer_place(rc3ds_pacer *pacer, uint32_t started, uint32_t to_run)
{
    atomic_store(&pacer->held, false);
    atomic_store(&pacer->started, started);
    if (to_run != RC3DS_PACER_AS_TOLD)
        order(pacer, to_run, false);
}

/* Read in the order the game writes them backwards: to_run, then held, then
   started, so a hold seen is never older than the order it follows. */
rc3ds_pacer_status rc3ds_pacer_status_now(rc3ds_pacer *pacer)
{
    uint32_t to_run = atomic_load(&pacer->to_run);
    bool held = atomic_load(&pacer->held);
    uint32_t started = atomic_load(&pacer->started);
    return (rc3ds_pacer_status){
        .held = held,
        .frame = started == 0 ? 0 : started - 1,
        .to_run = to_run,
    };
}
