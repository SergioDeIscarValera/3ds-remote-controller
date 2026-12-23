/* Serves the game's memory, and changes it between two frames. */
#include "live_ctr.h"

#include "code_ctr.h"
#include "crash_ctr.h"
#include "frame_job_ctr.h"
#include "frame_start_ctr.h"
#include "recording_ctr.h"
#include "restart_ctr.h"
#include "room_ctr.h"
#include "stops_ctr.h"

#include <3ds.h>

#define PAGE_SIZE 0x1000u
#define PAGE_MASK (PAGE_SIZE - 1u)
#define ISLANDS_SIZE (4u * PAGE_SIZE)
#define ANYTHING (MEMPERM_READ | MEMPERM_WRITE | MEMPERM_EXECUTE)
#define FRAME_TIMEOUT_NS 1000000000LL

extern u32 __ctru_linear_heap;

/* Jumps from the game's code to memory a branch does not reach, of two words each: one for
   each function that a reload replaced or a profile hooks. */
static u32 islands[ISLANDS_SIZE / sizeof(u32)] __attribute__((aligned(PAGE_SIZE)));

/* Whether every byte of the range is mapped with the permission. */
static bool allows(u32 address, u32 size, u32 permission)
{
    MemInfo memory;
    PageInfo page;
    u32 end = address + size;

    if (end < address)
        return false;
    for (u32 at = address; at < end; at = memory.base_addr + memory.size) {
        if (R_FAILED(svcQueryMemory(&memory, &page, at)) ||
            (memory.perm & permission) != permission || memory.size == 0)
            return false;
    }
    return true;
}

/* The GPU and the DSP use linear memory without a look at the CPU's caches. */
static void agree_with_the_devices(u32 address)
{
    if (address >= __ctru_linear_heap && address - __ctru_linear_heap < envGetLinearHeapSize())
        ctr_code_flush_caches();
}

static const void *reach(void *context, uint32_t address, uint32_t size)
{
    (void)context;
    if (!allows(address, size, MEMPERM_READ))
        return NULL;
    agree_with_the_devices(address);
    return (const void *)address;
}

static bool write_memory(void *context, uint32_t address, rc3ds_span data)
{
    (void)context;
    if (!allows(address, data.length, MEMPERM_READ | MEMPERM_WRITE))
        return false;
    ctr_recording_write(address, data.data, data.length);
    agree_with_the_devices(address);
    return true;
}

static uint32_t reserve(void *context, uint32_t size)
{
    (void)context;
    u32 rounded = (size + PAGE_MASK) & ~PAGE_MASK;
    if (rounded < size)
        return 0;
    void *memory = ctr_room_take(rounded);
    if (memory == NULL || !ctr_code_allow((u32)memory, rounded, ANYTHING))
        return 0;
    ctr_recording_add_memory(memory, rounded);
    return (uint32_t)memory;
}

/* Copies what of a range the game may write itself, or the rest. */
static bool copy_range(const rc3ds_memory_copy *copy, bool writable)
{
    MemInfo memory;
    PageInfo page;

    for (u32 done = 0; done < copy->size;) {
        u32 to = copy->target + done;
        if (R_FAILED(svcQueryMemory(&memory, &page, to)))
            return false;
        u32 length = memory.base_addr + memory.size - to;
        if (length > copy->size - done)
            length = copy->size - done;
        const void *source = copy->source == 0 ? NULL : (const void *)(copy->source + done);
        done += length;
        if (((memory.perm & MEMPERM_WRITE) != 0) != writable)
            continue;
        if (writable)
            ctr_recording_write(to, source, length);
        else if (!ctr_code_write(to, source, length, memory.perm))
            return false;
    }
    return true;
}

static bool copy_all(rc3ds_span copies, bool writable)
{
    for (uint32_t index = 0; index < rc3ds_live_copy_count(copies); index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        if (!copy_range(&copy, writable))
            return false;
    }
    ctr_code_flush_caches();
    return true;
}

/* A jump in the game's code counts from the moment it is written, for the other threads
   too. What it leads to is there before. */
bool ctr_live_apply(rc3ds_span copies)
{
    return copy_all(copies, true) && copy_all(copies, false);
}

static bool reaches_all(rc3ds_span copies)
{
    for (uint32_t index = 0; index < rc3ds_live_copy_count(copies); index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        if ((copy.source != 0 && !allows(copy.source, copy.size, MEMPERM_READ)) ||
            !allows(copy.target, copy.size, MEMPERM_READ))
            return false;
    }
    return true;
}

typedef struct {
    rc3ds_span copies;
    bool applied;
} patch_job;

static void apply(void *context)
{
    patch_job *job = context;
    job->applied = ctr_live_apply(job->copies);
}

static rc3ds_live_result patch(void *context, rc3ds_span copies)
{
    (void)context;
    if (!reaches_all(copies))
        return RC3DS_LIVE_UNREACHABLE;
    patch_job job = {.copies = copies};
    if (ctr_main_thread_is_parked())
        apply(&job);
    else if (!ctr_frame_job_run(apply, &job, FRAME_TIMEOUT_NS))
        return RC3DS_LIVE_NO_FRAME;
    return job.applied ? RC3DS_LIVE_DONE : RC3DS_LIVE_UNREACHABLE;
}

static rc3ds_live_frame frame(void *context)
{
    (void)context;
    return ctr_frame_start_known() ? ctr_frame_start_place() : (rc3ds_live_frame){0};
}

static rc3ds_live_result resume(void *context)
{
    (void)context;
    return ctr_crash_resume();
}

static rc3ds_live_result restart(void *context, const rc3ds_live_restart *wanted)
{
    (void)context;
    if (!reaches_all(wanted->copies))
        return RC3DS_LIVE_UNREACHABLE;
    if (ctr_crash_holds_the_game())
        return RC3DS_LIVE_CANNOT_RESUME;
    ctr_restart_ask(wanted);
    return RC3DS_LIVE_DONE;
}

static uint32_t starts(void *context)
{
    (void)context;
    return ctr_restart_starts();
}

rc3ds_live_port ctr_live_port(uint64_t run)
{
    bool islands_run = ctr_code_allow((u32)islands, sizeof islands, ANYTHING);
    return (rc3ds_live_port){
        .run = run,
        .islands = (uint32_t)islands,
        .islands_size = islands_run ? sizeof islands : 0,
        .reach = reach,
        .write = write_memory,
        .reserve = reserve,
        .patch = patch,
        .frame = frame,
        .resume = resume,
        .restart = restart,
        .starts = starts,
    };
}
