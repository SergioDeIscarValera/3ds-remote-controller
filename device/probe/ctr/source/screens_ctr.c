#include "screens_ctr.h"

#include "frame_job_ctr.h"
#include "rc3ds/ctr_screens.h"
#include "room_ctr.h"

#define HANDOFF_TIMEOUT_NS 100000000LL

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

uint32_t ctr_screens_show(void *context, rc3ds_screens_reader read, void *reader)
{
    (void)context;
    screens_look seen = {.read = read, .reader = reader, .between_frames = true};
    if (!ctr_frame_job_run(look_now, &seen, HANDOFF_TIMEOUT_NS)) {
        seen.between_frames = false;
        look_now(&seen);
    }
    return seen.result;
}
