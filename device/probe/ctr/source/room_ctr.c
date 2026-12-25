#include "room_ctr.h"

#include <3ds.h>

#include <malloc.h>
#include <reent.h>
#include <unistd.h>

#define PAGE_MASK 0xFFFu
#define NEVER_TRIM (-1)

extern char *fake_heap_end;

uint32_t ctr_room_left(void)
{
    uintptr_t reached = ((uintptr_t)sbrk(0) + PAGE_MASK) & ~PAGE_MASK;
    uintptr_t end = (uintptr_t)fake_heap_end;
    return reached < end ? (uint32_t)(end - reached) : 0;
}

void ctr_room_open(void)
{
    mallopt(M_TRIM_THRESHOLD, NEVER_TRIM);
}

static void *lower_the_end(const char *expected, uint32_t size)
{
    uint32_t rounded = (size + PAGE_MASK) & ~PAGE_MASK;
    char *taken = NULL;
    __malloc_lock(_REENT);
    if ((expected == NULL || expected == fake_heap_end) && rounded >= size &&
        rounded <= ctr_room_left()) {
        fake_heap_end -= rounded;
        taken = fake_heap_end;
    }
    __malloc_unlock(_REENT);
    return taken;
}

void *ctr_room_take(uint32_t size)
{
    return lower_the_end(NULL, size);
}

void *ctr_room_extend(void *taken, uint32_t by)
{
    return taken != NULL ? lower_the_end(taken, by) : NULL;
}
