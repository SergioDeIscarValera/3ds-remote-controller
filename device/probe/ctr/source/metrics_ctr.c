/* Times the game's frames. probe.mk wraps the calls through which a game waits
   for the GPU and the display, so the main thread's waits can be taken out of
   its frame time. A game whose main thread waits on another thread of its own,
   with a LightEvent for example, has that wait counted as CPU time. GPU time is
   the drawing time GSP's performance log adds up, which a game that uses that
   log itself would reset. A game shows its frames in time when it takes no more refreshes
   of the display than those it waits for: one for each gspWaitForVBlank, and what
   C3D_FrameRate asks for at each frame that citro3d synchronizes. */
#include "metrics_ctr.h"

#include "clock_ctr.h"
#include "crash_ctr.h"
#include "gpu_ctr.h"
#include "recording_ctr.h"
#include "threads_ctr.h"
#include "trace_ctr.h"

#include <3ds.h>

#include <malloc.h>
#include <unistd.h>

#define GPU_TIMEOUT_TICKS (SYSCLOCK_ARM11 / 4)
#define REFRESHES_PER_SECOND 60.0f
#define SAME_RATE 0.0f

extern u32 __ctru_heap;

void __real_gspWaitForEvent(GSPGPU_Event id, bool next_event);
GSPGPU_Event __real_gspWaitForAnyEvent(void);
bool __real_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout);
float C3D_FrameRate(float fps) __attribute__((weak));

static rc3ds_metrics metrics;
static bool gpu_timed;
static gxCmdQueue_s *drawing;
static u64 last_event;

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

static u64 end_wait(void)
{
    u64 now = ctr_clock_now();
    ctr_trace_wait_ends();
    rc3ds_metrics_wait_end(&metrics, now);
    return now;
}

void ctr_metrics_wait_end(void)
{
    if (ctr_on_the_main_thread())
        end_wait();
}

static uint32_t refreshes_of_a_frame(void)
{
    float each = REFRESHES_PER_SECOND / C3D_FrameRate(SAME_RATE);
    uint32_t whole = (uint32_t)each;
    return (float)whole < each ? whole + 1 : whole;
}

/* citro3d waits for any event until the one of the display comes, so that was the last. A
   replay that hurries does not come here, and its frames start with the FPSCR that they had:
   what is worked out here leaves no trace in it. */
void ctr_metrics_citro3d_waited(void)
{
    if (!ctr_on_the_main_thread())
        return;
    unsigned fpscr = __builtin_arm_get_fpscr();
    uint32_t refreshes = refreshes_of_a_frame();
    __builtin_arm_set_fpscr(fpscr);
    rc3ds_metrics_refreshed(&metrics, last_event, refreshes);
}

static bool is_of_the_display(GSPGPU_Event id)
{
    return id == GSPGPU_EVENT_VBlank0 || id == GSPGPU_EVENT_VBlank1;
}

void __wrap_gspWaitForEvent(GSPGPU_Event id, bool next_event)
{
    if (is_of_the_display(id) && ctr_recording_hurries())
        return;
    if (!ctr_on_the_main_thread()) {
        __real_gspWaitForEvent(id, next_event);
        return;
    }
    ctr_metrics_wait_begin();
    __real_gspWaitForEvent(id, next_event);
    u64 now = end_wait();
    if (id == GSPGPU_EVENT_VBlank0 && next_event)
        rc3ds_metrics_refreshed(&metrics, now, 1);
}

GSPGPU_Event __wrap_gspWaitForAnyEvent(void)
{
    if (!ctr_on_the_main_thread())
        return __real_gspWaitForAnyEvent();
    ctr_metrics_wait_begin();
    GSPGPU_Event event = __real_gspWaitForAnyEvent();
    last_event = end_wait();
    return event;
}

bool __wrap_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout)
{
    bool for_ever = timeout < 0;
    drawing = queue;
    ctr_metrics_wait_begin();
    bool done = for_ever ? ctr_gpu_finishes(queue) : __real_gxCmdQueueWait(queue, timeout);
    ctr_metrics_wait_end();
    if (for_ever && !done)
        ctr_crash_gpu_hangs(queue, (u32)__builtin_return_address(0), ctr_stack_pointer());
    return done;
}

void ctr_metrics_wait_for_the_gpu(void)
{
    if (drawing != NULL)
        __real_gxCmdQueueWait(drawing, GPU_TIMEOUT_TICKS);
}
