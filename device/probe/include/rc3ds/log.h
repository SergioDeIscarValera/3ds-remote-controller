#ifndef RC3DS_LOG_H
#define RC3DS_LOG_H

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_LOG_CAPACITY 0x8000u

/* The last RC3DS_LOG_CAPACITY bytes a game wrote, addressed by how many bytes
   came before them. One thread writes at a time; another may read meanwhile
   without a lock, which a higher-priority reader on the same core needs. */
typedef struct {
    uint8_t bytes[RC3DS_LOG_CAPACITY];
    atomic_uint_least32_t reserved;
    atomic_uint_least32_t written;
} rc3ds_log;

void rc3ds_log_init(rc3ds_log *log);

void rc3ds_log_write(rc3ds_log *log, const uint8_t *data, size_t length);

/* Copies up to capacity bytes from cursor on and returns how many. *start is
   where they begin: later than cursor when older bytes were overwritten, and
   the oldest kept byte when cursor lies beyond what was written. */
size_t rc3ds_log_read(rc3ds_log *log, uint32_t cursor, uint8_t *out, size_t capacity,
                      uint32_t *start);

/* How many bytes were ever written. */
uint32_t rc3ds_log_end(rc3ds_log *log);

#endif
