/* Changes what the game may only read: its code and its constants.

   Luma3DS maps the physical memory once more, uncached and writable, for every process.
   Written there, a page of the game keeps its permission: a stray write of the game still
   faults, and no thread runs into a page that the kernel is changing. Where that mapping
   is not there, the page is made writable for as long as the write takes. */
#include "code_ctr.h"

#include <string.h>

#define PAGE_SIZE 0x1000u
#define PAGE_MASK (PAGE_SIZE - 1u)
#define LUMA_VERSION_INFO_TYPE 0x10000
#define LUMA_MAPS_MEMORY_SINCE SYSTEM_VERSION(8, 0, 0)
#define PHYSICAL_MEMORY 0x80000000u
#define FCRAM_START 0x20000000u
#define FCRAM_END 0x30000000u

static Handle own_process;

static u32 page_of(u32 address)
{
    return address & ~PAGE_MASK;
}

bool ctr_code_allow(u32 address, u32 size, u32 permission)
{
    u32 first = page_of(address);
    u32 length = page_of(address + size + PAGE_MASK) - first;
    if (own_process == 0 && R_FAILED(svcDuplicateHandle(&own_process, CUR_PROCESS_HANDLE)))
        return false;
    return R_SUCCEEDED(
        svcControlProcessMemory(own_process, first, 0, length, MEMOP_PROT, permission));
}

static bool memory_is_mapped_again(void)
{
    s64 luma = 0;
    return R_SUCCEEDED(svcGetSystemInfo(&luma, LUMA_VERSION_INFO_TYPE, 0)) &&
           luma >= LUMA_MAPS_MEMORY_SINCE;
}

static u32 translated(u32 address)
{
    register u32 result __asm__("r0") = address;
    register u32 to_write __asm__("r1") = 0;
    __asm__ volatile("svc 0x90" : "+r"(result), "+r"(to_write)::"r2", "r3", "r12", "cc");
    return result;
}

/* The processor answers in a register that another thread's question may change before it is
   read. */
static u32 physical_address(u32 address)
{
    u32 before = translated(address);
    for (;;) {
        u32 again = translated(address);
        if (again == before)
            return again;
        before = again;
    }
}

/* Uncached memory takes no unaligned access, which memcpy may make. Whole words let a
   thread that runs the code meanwhile see an instruction as it was or as it will be. */
static void write_uncached(u32 to, const u8 *from, u32 size)
{
    for (u32 length; size > 0; to += length, size -= length) {
        u32 value = 0;
        length = to % sizeof value == 0 && size >= sizeof value ? sizeof value : 1;
        if (from != NULL) {
            memcpy(&value, from, length);
            from += length;
        }
        if (length == sizeof value)
            *(volatile u32 *)to = value;
        else
            *(volatile u8 *)to = (u8)value;
    }
}

static bool write_physical(u32 address, const u8 *source, u32 size)
{
    for (u32 length; size > 0; address += length, size -= length) {
        u32 physical = physical_address(address);
        if (physical < FCRAM_START || physical >= FCRAM_END)
            return false;
        length = PAGE_SIZE - (address & PAGE_MASK);
        if (length > size)
            length = size;
        write_uncached(PHYSICAL_MEMORY | physical, source, length);
        if (source != NULL)
            source += length;
    }
    return true;
}

bool ctr_code_write(u32 address, const void *source, u32 size, u32 permission)
{
    if (memory_is_mapped_again())
        return write_physical(address, source, size);
    if (!ctr_code_allow(address, size, permission | MEMPERM_WRITE))
        return false;
    if (source == NULL)
        memset((void *)address, 0, size);
    else
        memcpy((void *)address, source, size);
    return ctr_code_allow(address, size, permission);
}

void ctr_code_flush_caches(void)
{
    __asm__ volatile("svc 0x92" ::: "r0", "r1", "r2", "r3", "r12", "memory", "cc");
    __asm__ volatile("svc 0x94" ::: "r0", "r1", "r2", "r3", "r12", "memory", "cc");
}
