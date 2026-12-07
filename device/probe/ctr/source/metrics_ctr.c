/* Times the game's frames. probe.mk wraps the calls through which a game waits
   for the GPU and the display, so the main thread's waits can be taken out of
   its frame time. A game whose main thread waits on another thread of its own,
   with a LightEvent for example, has that wait counted as CPU time. GPU time is
   the drawing time GSP's performance log adds up, which a game that uses that
   log itself would reset. */
#include "metrics_ctr.h"

#include <3ds.h>

#include <malloc.h>

void __real_gspWaitForEvent(GSPGPU_Event id, bool next_event);
GSPGPU_Event __real_gspWaitForAnyEvent(void);
bool __real_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout);

static rc3ds_metrics metrics;
static bool gpu_timed;

__attribute__((constructor)) static void prepare_metrics(void)
{
    rc3ds_metrics_init(&metrics, SYSCLOCK_ARM11);
}

rc3ds_metrics *ctr_metrics(void)
{
    return &metrics;
}

static bool on_the_main_thread(void)
{
    return threadGetCurrent() == NULL;
}

static uint32_t gpu_total_us(void)
{
    GSPGPU_PerfLog log;
    if (!gpu_timed)
        gpu_timed = R_SUCCEEDED(GSPGPU_SetPerfLogMode(true));
    if (!gpu_timed || R_FAILED(GSPGPU_GetPerfLog(&log)))
        return metrics.gpu_start_us;
    return log.entries[GSPGPU_EVENT_P3D].totalDurationUs;
}

void ctr_metrics_frame(void)
{
    uint32_t gpu = gpu_total_us();
    rc3ds_metrics_frame(&metrics, svcGetSystemTick(), gpu);
}

void ctr_memory_status(void *context, rc3ds_memory_status_response *out)
{
    (void)context;
    struct mallinfo heap = mallinfo();
    *out = (rc3ds_memory_status_response){
        .heap_used = (uint32_t)heap.uordblks,
        .heap_size = envGetHeapSize(),
        .linear_free = linearSpaceFree(),
        .linear_size = envGetLinearHeapSize(),
        .vram_free = vramSpaceFree(),
    };
}

void ctr_metrics_held(void)
{
    rc3ds_metrics_held(&metrics);
}

void ctr_metrics_wait_begin(void)
{
    if (on_the_main_thread())
        rc3ds_metrics_wait_begin(&metrics, svcGetSystemTick());
}

void ctr_metrics_wait_end(void)
{
    if (on_the_main_thread())
        rc3ds_metrics_wait_end(&metrics, svcGetSystemTick());
}

void __wrap_gspWaitForEvent(GSPGPU_Event id, bool next_event)
{
    ctr_metrics_wait_begin();
    __real_gspWaitForEvent(id, next_event);
    ctr_metrics_wait_end();
}

GSPGPU_Event __wrap_gspWaitForAnyEvent(void)
{
    ctr_metrics_wait_begin();
    GSPGPU_Event event = __real_gspWaitForAnyEvent();
    ctr_metrics_wait_end();
    return event;
}

bool __wrap_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout)
{
    ctr_metrics_wait_begin();
    bool done = __real_gxCmdQueueWait(queue, timeout);
    ctr_metrics_wait_end();
    return done;
}
