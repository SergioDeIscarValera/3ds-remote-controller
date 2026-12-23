#include "screens_ctr.h"

#include "frame_job_ctr.h"
#include "rc3ds/ctr_screens.h"
#include "rc3ds/pacer.h"
#include "room_ctr.h"

#define HANDOFF_TIMEOUT_NS 100000000LL
#define STEP_POLL_NS 1000000LL
#define POLLS_WITHOUT_A_FRAME 500

typedef struct {
    rc3ds_screens_reader read;
    void *reader;
    bool between_frames;
    uint32_t result;
} screens_look;

void *ctr_screens_allocate(size_t size)
{
    return ctr_room_take((uint32_t)size);
}

static void look_now(void *context)
{
    screens_look *seen = context;
    seen->result = rc3ds_show_screens(seen->read, seen->reader, seen->between_frames);
}

static void wait_for_the_steps(rc3ds_pacer *pacer)
{
    uint32_t started = rc3ds_pacer_started(pacer);
    for (int polls = 0; rc3ds_pacer_ends_a_step(pacer) && polls < POLLS_WITHOUT_A_FRAME; polls++) {
        svcSleepThread(STEP_POLL_NS);
        uint32_t now = rc3ds_pacer_started(pacer);
        if (now != started)
            polls = 0;
        started = now;
    }
}

uint32_t ctr_screens_show(void *pacer, rc3ds_screens_reader read, void *reader)
{
    wait_for_the_steps(pacer);
    screens_look seen = {.read = read, .reader = reader, .between_frames = true};
    if (!ctr_frame_job_run(look_now, &seen, HANDOFF_TIMEOUT_NS)) {
        seen.between_frames = false;
        look_now(&seen);
    }
    return seen.result;
}
