#include "screens_ctr.h"

#include "frame_job_ctr.h"
#include "rc3ds/ctr_screens.h"
#include "room_ctr.h"

#include <3ds.h>

#define HANDOFF_TIMEOUT_NS 100000000LL

static struct {
    uint32_t result;
    rc3ds_screen_copy copy;
} screens;

void *ctr_screens_allocate(size_t size)
{
    return ctr_room_take((uint32_t)size);
}

static void copy_screens(void *context)
{
    (void)context;
    screens.result = rc3ds_copy_screens(&screens.copy);
}

uint32_t ctr_screens_capture(void *context, rc3ds_screenshot *out)
{
    (void)context;
    screens.copy.allocate = ctr_screens_allocate;
    bool between_frames = ctr_frame_job_run(copy_screens, NULL, HANDOFF_TIMEOUT_NS);
    if (!between_frames)
        copy_screens(NULL);
    screens.copy.taken.layout.between_frames = between_frames ? 1 : 0;
    *out = screens.copy.taken;
    return screens.result;
}
