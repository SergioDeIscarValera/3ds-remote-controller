/* Changes the game's code while it runs. The kernel maps code read-only and keeps the
   instruction cache apart from the data cache; svcControlProcessMemory lifts the first
   and Luma3DS's own kernel calls see to the second. A page is writable only while a
   patch is applied, so a stray write of the game still faults. */
#include "live_ctr.h"

#include "crash_ctr.h"
#include "frame_job_ctr.h"
#include "frame_start_ctr.h"
#include "restart_ctr.h"

#include <3ds.h>

#include <malloc.h>
#include <string.h>

#define PAGE_SIZE 0x1000u
#define PAGE_MASK (PAGE_SIZE - 1u)
#define ANYTHING (MEMPERM_READ | MEMPERM_WRITE | MEMPERM_EXECUTE)
#define FRAME_TIMEOUT_NS 1000000000LL

static struct {
    Handle process;
    bool islands_open;
} live;

/* Jumps from the game's code to memory a branch does not reach. */
static u32 islands[PAGE_SIZE / sizeof(u32)] __attribute__((aligned(PAGE_SIZE)));

static void flush_data_cache(void)
{
    __asm__ volatile("svc 0x92" ::: "r0", "r1", "r2", "r3", "r12", "memory", "cc");
}

static void invalidate_instruction_cache(void)
{
    __asm__ volatile("svc 0x94" ::: "r0", "r1", "r2", "r3", "r12", "memory", "cc");
}

static u32 page_of(u32 address)
{
    return address & ~PAGE_MASK;
}

static bool protect(u32 address, u32 size, u32 permission)
{
    u32 first = page_of(address);
    u32 length = page_of(address + size + PAGE_MASK) - first;
    if (live.process == 0 && R_FAILED(svcDuplicateHandle(&live.process, CUR_PROCESS_HANDLE)))
        return false;
    return R_SUCCEEDED(
        svcControlProcessMemory(live.process, first, 0, length, MEMOP_PROT, permission));
}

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

static const void *reach(void *context, uint32_t address, uint32_t size)
{
    (void)context;
    return allows(address, size, MEMPERM_READ) ? (const void *)address : NULL;
}

/* Zeros when source is NULL. */
static void write_bytes(u32 address, const void *source, u32 size)
{
    if (source == NULL)
        memset((void *)address, 0, size);
    else
        memcpy((void *)address, source, size);
}

static bool write_memory(void *context, uint32_t address, rc3ds_span data)
{
    (void)context;
    if (!allows(address, data.length, MEMPERM_READ | MEMPERM_WRITE))
        return false;
    write_bytes(address, data.data, data.length);
    return true;
}

static uint32_t reserve(void *context, uint32_t size)
{
    (void)context;
    u32 rounded = page_of(size + PAGE_MASK);
    if (rounded < size)
        return 0;
    void *memory = memalign(PAGE_SIZE, rounded);
    if (memory == NULL)
        return 0;
    if (!protect((u32)memory, rounded, ANYTHING)) {
        free(memory);
        return 0;
    }
    return (uint32_t)memory;
}

/* Copies one range a mapping at a time, giving each back the permission it had. */
static bool copy_range(const rc3ds_memory_copy *copy)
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
        bool writable = (memory.perm & MEMPERM_WRITE) != 0;
        if (!writable && !protect(to, length, memory.perm | MEMPERM_WRITE))
            return false;
        write_bytes(to, copy->source == 0 ? NULL : (const void *)(copy->source + done),
                            length);
        if (!writable && !protect(to, length, memory.perm))
            return false;
        done += length;
    }
    return true;
}

bool ctr_live_apply(rc3ds_span copies)
{
    bool applied = true;
    for (uint32_t index = 0; index < rc3ds_live_copy_count(copies); index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        applied = copy_range(&copy) && applied;
    }
    flush_data_cache();
    invalidate_instruction_cache();
    return applied;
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
    if (rc3ds_crash_happened(ctr_crash()))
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
    live.islands_open = protect((u32)islands, sizeof islands, ANYTHING);
    return (rc3ds_live_port){
        .run = run,
        .islands = (uint32_t)islands,
        .islands_size = live.islands_open ? sizeof islands : 0,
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
