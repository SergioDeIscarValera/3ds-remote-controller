#include "screens_ctr.h"

#include "frame_job_ctr.h"
#include "metrics_ctr.h"
#include "rc3ds/ctr_screens.h"
#include "rc3ds/pacer.h"
#include "room_ctr.h"

#include <stdatomic.h>

#define HANDOFF_TIMEOUT_NS 100000000LL
#define STEP_POLL_NS 1000000LL
#define POLLS_WITHOUT_A_FRAME 500
#define SCREENS 2

typedef struct {
    rc3ds_screens_reader read;
    void *reader;
    bool between_frames;
    uint32_t result;
} screens_look;

/* What the game presented last on each screen, in the entry that newest tells. The display
   only shows it from its next refresh on, and so not yet when a step has just ended. */
static struct {
    GSPGPU_CaptureInfoEntry framebuffers[2];
    atomic_uint newest;
} presented[SCREENS];

bool __real_gspPresentBuffer(unsigned screen, unsigned swap, const void *left, const void *right,
                             u32 stride, u32 mode);

bool __wrap_gspPresentBuffer(unsigned screen, unsigned swap, const void *left, const void *right,
                             u32 stride, u32 mode)
{
    if (screen < SCREENS) {
        unsigned next = 1 - atomic_load(&presented[screen].newest);
        presented[screen].framebuffers[next] = (GSPGPU_CaptureInfoEntry){
            .framebuf0_vaddr = (u32 *)left,
            .framebuf1_vaddr = (u32 *)right,
            .format = mode,
            .framebuf_widthbytesize = stride,
        };
        atomic_store(&presented[screen].newest, next);
    }
    return __real_gspPresentBuffer(screen, swap, left, right, stride, mode);
}

static uint32_t show_presented(rc3ds_screens_reader read, void *reader, bool between_frames)
{
    GSPGPU_CaptureInfo last;
    for (unsigned screen = 0; screen < SCREENS; screen++) {
        unsigned newest = atomic_load(&presented[screen].newest);
        last.screencapture[screen] = presented[screen].framebuffers[newest];
        if (last.screencapture[screen].framebuf0_vaddr == NULL)
            return rc3ds_show_screens(read, reader, between_frames);
    }
    return rc3ds_show_framebuffers(&last, read, reader, between_frames);
}

void *ctr_screens_allocate(size_t size)
{
    return ctr_room_take((uint32_t)size);
}

static void look_now(void *context)
{
    screens_look *seen = context;
    if (seen->between_frames)
        ctr_metrics_wait_for_the_gpu();
    seen->result = show_presented(seen->read, seen->reader, seen->between_frames);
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

uint32_t ctr_screens_glance(void *context, rc3ds_screens_reader read, void *reader)
{
    (void)context;
    return show_presented(read, reader, false);
}
