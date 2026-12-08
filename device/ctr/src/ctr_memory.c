#include "rc3ds/ctr_memory.h"

#include <3ds.h>

size_t rc3ds_readable_size(const void *start, size_t size)
{
    MemInfo memory;
    PageInfo page;
    u32 address = (u32)start;

    if (R_FAILED(svcQueryMemory(&memory, &page, address)) || (memory.perm & MEMPERM_READ) == 0)
        return 0;
    size_t available = memory.base_addr + memory.size - address;
    return size < available ? size : available;
}
