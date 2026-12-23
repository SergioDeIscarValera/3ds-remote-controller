#ifndef RC3DS_LOCK_H
#define RC3DS_LOCK_H

#include <stddef.h>

/* A lock of the platform's; with NULL calls it is none, for what one thread alone uses. */
typedef struct {
    void (*lock)(void *context);
    void (*unlock)(void *context);
    void *context;
} rc3ds_lock;

static inline void rc3ds_lock_take(const rc3ds_lock *lock)
{
    if (lock->lock != NULL)
        lock->lock(lock->context);
}

static inline void rc3ds_lock_give(const rc3ds_lock *lock)
{
    if (lock->unlock != NULL)
        lock->unlock(lock->context);
}

#endif
