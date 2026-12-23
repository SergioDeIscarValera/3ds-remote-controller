/* Knows the threads of the game and its libraries. libctru keeps no list of them, and gives
   each a stack from the game's heap. The first starts before any constructor runs. */
#include "threads_ctr.h"

#include <3ds.h>

#include <malloc.h>

Thread __real_threadCreate(ThreadFunc entrypoint, void *arg, size_t stack_size, int prio,
                           int core_id, bool detached);

#define UNLOCKED 1

typedef struct {
    rc3ds_memory_range memory;
    Handle ended;
} live_thread;

static struct {
    LightLock guard;
    live_thread live[CTR_THREADS_MOST];
    uint32_t count;
    bool changed;
} threads = {.guard = UNLOCKED};

static const void *main_thread;

__attribute__((constructor)) static void know_the_main_thread(void)
{
    main_thread = getThreadLocalStorage();
}

bool ctr_on_the_main_thread(void)
{
    return getThreadLocalStorage() == main_thread;
}

static void drop_the_ended(void)
{
    uint32_t left = 0;
    for (uint32_t index = 0; index < threads.count; index++) {
        live_thread *thread = &threads.live[index];
        if (svcWaitSynchronization(thread->ended, 0) != 0) {
            threads.live[left++] = *thread;
            continue;
        }
        svcCloseHandle(thread->ended);
        threads.changed = true;
    }
    threads.count = left;
}

/* In the order of their addresses. */
static void add(Thread thread, Handle ended)
{
    uint8_t *start = (uint8_t *)thread;
    LightLock_Lock(&threads.guard);
    drop_the_ended();
    threads.changed = true;
    if (threads.count == CTR_THREADS_MOST) {
        svcCloseHandle(ended);
    } else {
        uint32_t place = threads.count++;
        for (; place > 0 && threads.live[place - 1].memory.start > start; place--)
            threads.live[place] = threads.live[place - 1];
        threads.live[place] =
            (live_thread){.memory = {start, malloc_usable_size(thread)}, .ended = ended};
    }
    LightLock_Unlock(&threads.guard);
}

/* A thread is detached only once its handle is kept: a detached one may be gone before. */
Thread __wrap_threadCreate(ThreadFunc entrypoint, void *arg, size_t stack_size, int prio,
                           int core_id, bool detached)
{
    Handle ended = 0;
    Thread thread = __real_threadCreate(entrypoint, arg, stack_size, prio, core_id, false);
    if (thread == NULL)
        return NULL;
    if (R_SUCCEEDED(svcDuplicateHandle(&ended, threadGetHandle(thread))))
        add(thread, ended);
    if (detached)
        threadDetach(thread);
    return thread;
}

bool ctr_threads_changed(void)
{
    LightLock_Lock(&threads.guard);
    drop_the_ended();
    bool changed = threads.changed;
    threads.changed = false;
    LightLock_Unlock(&threads.guard);
    return changed;
}

uint32_t ctr_threads_memory(rc3ds_memory_range *ranges)
{
    LightLock_Lock(&threads.guard);
    uint32_t count = threads.count;
    for (uint32_t index = 0; index < count; index++)
        ranges[index] = threads.live[index].memory;
    LightLock_Unlock(&threads.guard);
    return count;
}
