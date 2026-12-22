#include "frame_job_ctr.h"

#include "crash_ctr.h"

#include <stdatomic.h>

#define CRASH_POLL_NS 50000000LL

enum { IDLE, WANTED, RUNNING };

static struct {
    atomic_int stage;
    LightEvent done;
    void (*job)(void *context);
    void *context;
} handoff;

void ctr_frame_jobs_init(void)
{
    atomic_init(&handoff.stage, IDLE);
    LightEvent_Init(&handoff.done, RESET_ONESHOT);
}

void ctr_frame_jobs_between_frames(void)
{
    int wanted = WANTED;
    if (!atomic_compare_exchange_strong(&handoff.stage, &wanted, RUNNING))
        return;
    handoff.job(handoff.context);
    atomic_store(&handoff.stage, IDLE);
    LightEvent_Signal(&handoff.done);
}

bool ctr_frame_job_run(void (*job)(void *context), void *context, s64 timeout_ns)
{
    handoff.job = job;
    handoff.context = context;
    LightEvent_Clear(&handoff.done);
    atomic_store(&handoff.stage, WANTED);
    if (LightEvent_WaitTimeout(&handoff.done, timeout_ns) == 0)
        return true;
    int wanted = WANTED;
    if (atomic_compare_exchange_strong(&handoff.stage, &wanted, IDLE))
        return false;
    while (LightEvent_WaitTimeout(&handoff.done, CRASH_POLL_NS) != 0) {
        if (rc3ds_crash_happened(ctr_crash()))
            return false;
    }
    return true;
}
