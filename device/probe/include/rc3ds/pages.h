#ifndef RC3DS_PAGES_H
#define RC3DS_PAGES_H

#include <stdint.h>

#define RC3DS_PAGE_SIZE 4096u

/* Whole pages of memory, which start at a page boundary. */

/* Two pages with the same digest hold the same: it is as good as comparing them, and reads
   only one. It is no defence against someone who makes up pages. */
uint64_t rc3ds_page_digest(const void *page);

void rc3ds_page_copy(void *to, const void *from);

#endif
