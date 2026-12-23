/* Times the game's frames. probe.mk wraps the calls through which a game waits
   for the GPU and the display, so the main thread's waits can be taken out of
   its frame time. A game whose main thread waits on another thread of its own,
   with a LightEvent for example, has that wait counted as CPU time. GPU time is
   the drawing time GSP's performance log adds up, which a game that uses that
   log itself would reset. */
#include "metrics_ctr.h"

#include "clock_ctr.h"
#include "crash_ctr.h"
#include "recording_ctr.h"
#include "threads_ctr.h"
#include "trace_ctr.h"

#include <3ds.h>

#include <malloc.h>
#include <unistd.h>

#define GPU_TIMEOUT_TICKS (SYSCLOCK_ARM11 / 4)

extern u32 __ctru_heap;

void __real_gspWaitForEvent(GSPGPU_Event id, bool next_event);
GSPGPU_Event __real_gspWaitForAnyEvent(void);
bool __real_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout);

static rc3ds_metrics metrics;
static bool gpu_timed;
static gxCmdQueue_s *drawing;

__attribute__((constructor)) static void prepare_metrics(void)
{
    rc3ds_metrics_init(&metrics, SYSCLOCK_ARM11);
}

rc3ds_metrics *ctr_metrics(void)
{
    return &metrics;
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

void ctr_metrics_frame(uint32_t number)
{
    uint32_t gpu = gpu_total_us();
    rc3ds_metrics_frame(&metrics, ctr_clock_now(), gpu);
    rc3ds_metrics_name(&metrics, number);
}

/* After a crash, all that malloc ever took: a look at its lists may never end, when they
   are what broke or the crash left them locked. */
static uint32_t heap_used(void)
{
    if (rc3ds_crash_happened(ctr_crash()))
        return (uint32_t)((uintptr_t)sbrk(0) - __ctru_heap);
    struct mallinfo heap = mallinfo();
    return (uint32_t)heap.uordblks;
}

void ctr_memory_status(void *context, rc3ds_memory_status_response *out)
{
    (void)context;
    *out = (rc3ds_memory_status_response){
        .heap_used = heap_used(),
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
    if (!ctr_on_the_main_thread())
        return;
    rc3ds_metrics_wait_begin(&metrics, ctr_clock_now());
    ctr_trace_wait_begins();
}

void ctr_metrics_wait_end(void)
{
    if (!ctr_on_the_main_thread())
        return;
    ctr_trace_wait_ends();
    rc3ds_metrics_wait_end(&metrics, ctr_clock_now());
}

static bool is_of_the_display(GSPGPU_Event id)
{
    return id == GSPGPU_EVENT_VBlank0 || id == GSPGPU_EVENT_VBlank1;
}

void __wrap_gspWaitForEvent(GSPGPU_Event id, bool next_event)
{
    if (is_of_the_display(id) && ctr_recording_hurries())
        return;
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
    drawing = queue;
    ctr_metrics_wait_begin();
    bool done = __real_gxCmdQueueWait(queue, timeout);
    ctr_metrics_wait_end();
    return done;
}

void ctr_metrics_wait_for_the_gpu(void)
{
    if (drawing != NULL)
        __real_gxCmdQueueWait(drawing, GPU_TIMEOUT_TICKS);
}
