/* A GPU that hangs. The emulators run command lists that the console's GPU never finishes,
   and libctru waits for it for ever. */
#include "gpu_ctr.h"

#include "clock_ctr.h"

#include <inttypes.h>
#include <stdio.h>

#define PATIENCE_TICKS ((s64)SYSCLOCK_ARM11 * 2)

enum { GX_DMA, GX_COMMAND_LIST, GX_FILL, GX_TRANSFER, GX_COPY };

bool __real_gxCmdQueueWait(gxCmdQueue_s *queue, s64 timeout);
/* libctru's own, which its thread for the GPU calls as each command ends. */
void gxCmdQueueInterrupt(GSPGPU_Event event);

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
