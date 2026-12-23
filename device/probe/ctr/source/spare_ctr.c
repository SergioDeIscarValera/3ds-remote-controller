#include "spare_ctr.h"

#include "clock_ctr.h"

#include <3ds.h>

#include <stdatomic.h>

#define STACK_SIZE 0x4000
#define LOWEST_PRIORITY 0x3F
#define DEFAULT_CORE (-2)
#define MOST_WAIT_TICKS (SYSCLOCK_ARM11 / 2)
#define MOST_WAIT_FOR_A_RUN_NS 100000000LL
#define JOIN_TIMEOUT_NS 1000000000ULL

static struct {
    Thread thread;
    LightEvent wanted;
    LightEvent done;
    void (*work)(void *context);
    void *context;
    atomic_bool ending;
    u64 began;
    int hurried_priority;
    bool busy;
    bool hurried;
} spare;

static void work_when_told(void *argument)
{
    (void)argument;
    for (;;) {
        LightEvent_Wait(&spare.wanted);
        if (atomic_load(&spare.ending))
            return;
        spare.work(spare.context);
        LightEvent_Signal(&spare.done);
    }
}

static void go_at(int priority)
{
    svcSetThreadPriority(threadGetHandle(spare.thread), priority);
}

void ctr_spare_hurry(void)
{
    if (!spare.busy || spare.hurried || threadGetCurrent() == spare.thread)
        return;
    go_at(spare.hurried_priority);
    spare.hurried = true;
}

static void begin(void (*work)(void *context), void *context)
{
    if (spare.hurried)
        go_at(LOWEST_PRIORITY);
    spare.hurried = false;
    spare.busy = true;
    spare.work = work;
    spare.context = context;
    spare.began = ctr_clock_now();
    LightEvent_Signal(&spare.wanted);
}

static void finish(void)
{
    if (!spare.busy)
        return;
    ctr_spare_hurry();
    LightEvent_Wait(&spare.done);
    spare.busy = false;
}

bool ctr_spare_busy(void)
{
    if (spare.busy && LightEvent_TryWait(&spare.done))
        spare.busy = false;
    if (spare.busy && ctr_clock_now() - spare.began > MOST_WAIT_TICKS)
        ctr_spare_hurry();
    return spare.busy;
}

void ctr_spare_run(void (*work)(void *context), void *context)
{
    if (spare.thread == NULL || ctr_spare_busy()) {
        work(context);
        return;
    }
    begin(work, context);
    if (LightEvent_WaitTimeout(&spare.done, MOST_WAIT_FOR_A_RUN_NS) != 0) {
        ctr_spare_hurry();
        LightEvent_Wait(&spare.done);
    }
    spare.busy = false;
}

const rc3ds_spare_time *ctr_spare_open(int hurried_priority)
{
    static const rc3ds_spare_time calls = {begin, finish};
    LightEvent_Init(&spare.wanted, RESET_ONESHOT);
    LightEvent_Init(&spare.done, RESET_ONESHOT);
    atomic_init(&spare.ending, false);
    spare.hurried_priority = hurried_priority;
    spare.thread =
        threadCreate(work_when_told, NULL, STACK_SIZE, LOWEST_PRIORITY, DEFAULT_CORE, false);
    return spare.thread == NULL ? NULL : &calls;
}

void ctr_spare_close(void)
{
    if (spare.thread == NULL)
        return;
    finish();
    atomic_store(&spare.ending, true);
    go_at(spare.hurried_priority);
    LightEvent_Signal(&spare.wanted);
    if (threadJoin(spare.thread, JOIN_TIMEOUT_NS) == 0)
        threadFree(spare.thread);
    spare.thread = NULL;
}
