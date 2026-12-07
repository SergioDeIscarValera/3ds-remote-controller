#include "rc3ds/log.h"

#include <string.h>

static uint32_t oldest_kept(uint32_t end)
{
    return end > RC3DS_LOG_CAPACITY ? end - RC3DS_LOG_CAPACITY : 0;
}

static void copy_in(rc3ds_log *log, uint32_t position, const uint8_t *data, size_t length)
{
    size_t offset = position % RC3DS_LOG_CAPACITY;
    size_t first = length < RC3DS_LOG_CAPACITY - offset ? length : RC3DS_LOG_CAPACITY - offset;
    memcpy(log->bytes + offset, data, first);
    memcpy(log->bytes, data + first, length - first);
}

static void copy_out(const rc3ds_log *log, uint32_t position, uint8_t *out, size_t length)
{
    size_t offset = position % RC3DS_LOG_CAPACITY;
    size_t first = length < RC3DS_LOG_CAPACITY - offset ? length : RC3DS_LOG_CAPACITY - offset;
    memcpy(out, log->bytes + offset, first);
    memcpy(out + first, log->bytes, length - first);
}

void rc3ds_log_init(rc3ds_log *log)
{
    atomic_init(&log->reserved, 0);
    atomic_init(&log->written, 0);
}

void rc3ds_log_write(rc3ds_log *log, const uint8_t *data, size_t length)
{
    uint32_t end = atomic_load(&log->written);
    uint32_t new_end = end + (uint32_t)length;

    if (length > RC3DS_LOG_CAPACITY) {
        data += length - RC3DS_LOG_CAPACITY;
        end = new_end - RC3DS_LOG_CAPACITY;
        length = RC3DS_LOG_CAPACITY;
    }
    atomic_store(&log->reserved, new_end);
    copy_in(log, end, data, length);
    atomic_store(&log->written, new_end);
}

size_t rc3ds_log_read(rc3ds_log *log, uint32_t cursor, uint8_t *out, size_t capacity,
                      uint32_t *start)
{
    uint32_t end = atomic_load(&log->written);
    uint32_t first = cursor > end || cursor < oldest_kept(end) ? oldest_kept(end) : cursor;
    size_t length = end - first < capacity ? end - first : capacity;

    copy_out(log, first, out, length);

    /* A write that started meanwhile may have overwritten the oldest bytes copied. */
    uint32_t still_valid = oldest_kept(atomic_load(&log->reserved));
    if (first < still_valid) {
        size_t lost = still_valid - first < length ? still_valid - first : length;
        memmove(out, out + lost, length - lost);
        first += (uint32_t)lost;
        length -= lost;
    }
    *start = first;
    return length;
}

uint32_t rc3ds_log_end(rc3ds_log *log)
{
    return atomic_load(&log->written);
}
