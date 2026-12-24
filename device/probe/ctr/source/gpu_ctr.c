/* A GPU that hangs. The emulators run command lists that the console's GPU never finishes,
   and libctru waits for it for ever. */
#include "gpu_ctr.h"

#include "clock_ctr.h"

#include <inttypes.h>
#include <stdio.h>

#define PATIENCE_TICKS ((s64)SYSCLOCK_ARM11 * 2)

enum { GX_DMA, GX_COMMAND_LIST, GX_FILL, GX_TRANSFER, GX_COPY };

Result __real_gspInit(void);
Result __real_svcCreateEvent(Handle *event, ResetType reset);
bool __real_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout);
bool __real_C3D_Init(size_t command_buffer_size) __attribute__((weak));
void __real_aptHook(aptHookCookie *cookie, aptHookFn callback, void *param);
/* libctru's own, which its thread for the GPU calls as each command ends. */
void gxCmdQueueInterrupt(GSPGPU_Event event);

static struct {
    const void *starting_on;
    Handle event;
} gsp;

static struct {
    bool starting;
    aptHookFn on_apt_event;
} citro3d;

static bool for_gsp(void)
{
    return gsp.starting_on == getThreadLocalStorage();
}

/* libctru takes an event each time it opens GSP, and never closes it. A program may have 32.
   Without one, libctru's thread for the GPU, which goes before nearly every other, waits
   for nothing and never rests. The last one is of no use to GSP when it opens again. */
Result __wrap_svcCreateEvent(Handle *event, ResetType reset)
{
    if (for_gsp() && gsp.event != 0)
        svcCloseHandle(gsp.event);
    Result created = __real_svcCreateEvent(event, reset);
    if (for_gsp())
        gsp.event = R_SUCCEEDED(created) ? *event : 0;
    return created;
}

Result __wrap_gspInit(void)
{
    gsp.starting_on = getThreadLocalStorage();
    Result started = __real_gspInit();
    gsp.starting_on = NULL;
    return started;
}

void ctr_gpu_send_all_again(void)
{
    if (citro3d.on_apt_event != NULL)
        citro3d.on_apt_event(APTHOOK_ONRESTORE, NULL);
}

/* citro3d hooks what it does when the game comes back from the HOME Menu as it starts. */
bool __wrap_C3D_Init(size_t command_buffer_size)
{
    citro3d.starting = true;
    bool started = __real_C3D_Init(command_buffer_size);
    citro3d.starting = false;
    return started;
}

void __wrap_aptHook(aptHookCookie *cookie, aptHookFn callback, void *param)
{
    if (citro3d.starting)
        citro3d.on_apt_event = callback;
    __real_aptHook(cookie, callback, param);
}

static bool finishes_in_time(gxCmdQueue_s *queue)
{
    for (;;) {
        u16 done = *(volatile u16 *)&queue->lastEntry;
        if (__real_gxCmdQueueWait(queue, PATIENCE_TICKS))
            return true;
        if (*(volatile u16 *)&queue->lastEntry == done)
            return false;
    }
}

/* The waits read the clock, which must not count as the game reading it. */
bool ctr_gpu_finishes(gxCmdQueue_s *queue)
{
    bool in_the_game = ctr_clock_in_the_game();
    ctr_clock_enter_probe();
    bool finished = finishes_in_time(queue);
    if (in_the_game)
        ctr_clock_leave_probe();
    return finished;
}

void ctr_gpu_tell_where(const gxCmdQueue_s *queue, char *message, size_t capacity)
{
    static const char *const names[] = {
        [GX_DMA] = "a DMA copy",      [GX_COMMAND_LIST] = "a command list",
        [GX_FILL] = "a memory fill",  [GX_TRANSFER] = "a display transfer",
        [GX_COPY] = "a texture copy",
    };
    int told = snprintf(message, capacity, "the GPU did not finish command %u of %u in 2 s",
                        queue->lastEntry + 1u, queue->numEntries);
    if (queue->lastEntry >= queue->numEntries)
        return;
    const u32 *command = queue->entries[queue->lastEntry].data;
    u8 kind = (u8)command[0];
    if (kind == GX_COMMAND_LIST)
        snprintf(message + told, capacity - (size_t)told,
                 ": a command list of %" PRIu32 " bytes at 0x%08" PRIx32, command[2], command[1]);
    else if (kind < sizeof names / sizeof *names)
        snprintf(message + told, capacity - (size_t)told, ": %s", names[kind]);
}

/* libctru drops a stopped queue as its next command ends, and this one never will. */
void ctr_gpu_give_up(gxCmdQueue_s *queue)
{
    gxCmdQueueStop(queue);
    gxCmdQueueInterrupt(GSPGPU_EVENT_P3D);
}
