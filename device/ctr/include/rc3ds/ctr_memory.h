#ifndef RC3DS_CTR_MEMORY_H
#define RC3DS_CTR_MEMORY_H

#include <stddef.h>

/* How many of the size bytes from start this process can read without a fault. */
size_t rc3ds_readable_size(const void *start, size_t size);

#endif
