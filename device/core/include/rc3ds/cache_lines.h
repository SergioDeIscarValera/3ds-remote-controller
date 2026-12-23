#ifndef RC3DS_CACHE_LINES_H
#define RC3DS_CACHE_LINES_H

#include <stdint.h>

#define RC3DS_CACHE_LINE_SIZE 32u

/* Memory by whole lines of the cache, read as fast as an ARM11 can. It starts at a word and
   size is a multiple of RC3DS_CACHE_LINE_SIZE. */

/* Two stretches of memory with the same digest hold the same: it is as good as comparing
   them, and reads only one. It is no defence against someone who makes up what they hold. */
uint64_t rc3ds_lines_digest(const void *lines, uint32_t size);

void rc3ds_lines_copy(void *to, const void *from, uint32_t size);

#endif
