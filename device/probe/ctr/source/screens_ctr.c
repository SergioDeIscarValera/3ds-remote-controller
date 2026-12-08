#include "screens_ctr.h"

#include "rc3ds/ctr_screens.h"

#include <3ds.h>

#include <stdatomic.h>

#define HANDOFF_TIMEOUT_NS 100000000LL

enum { IDLE, WANTED, COPYING };

static struct {
    atomic_int handoff;
    LightEvent copied;
    uint32_t result;
    rc3ds_screen_copy copy;
} screens;

void ctr_screens_init(void)
{
    atomic_init(&screens.handoff, IDLE);
    LightEvent_Init(&screens.copied, RESET_ONESHOT);
}

void ctr_screens_between_frames(void)
{
    int wanted = WANTED;
    if (!atomic_compare_exchange_strong(&screens.handoff, &wanted, COPYING))
        return;
    screens.result = rc3ds_copy_screens(&screens.copy);
    screens.copy.taken.layout.between_frames = 1;
    atomic_store(&screens.handoff, IDLE);
    LightEvent_Signal(&screens.copied);
}

uint32_t ctr_screens_capture(void *context, rc3ds_screenshot *out)
{
    (void)context;
    LightEvent_Clear(&screens.copied);
    atomic_store(&screens.handoff, WANTED);
    if (LightEvent_WaitTimeout(&screens.copied, HANDOFF_TIMEOUT_NS) != 0) {
        int wanted = WANTED;
        if (atomic_compare_exchange_strong(&screens.handoff, &wanted, IDLE)) {
            screens.result = rc3ds_copy_screens(&screens.copy);
            screens.copy.taken.layout.between_frames = 0;
        } else {
            LightEvent_Wait(&screens.copied);
        }
    }
    *out = screens.copy.taken;
    return screens.result;
}
