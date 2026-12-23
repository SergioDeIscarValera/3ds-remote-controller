#ifndef RC3DS_CODE_CTR_H
#define RC3DS_CODE_CTR_H

#include <3ds.h>

#include <stdbool.h>

/* Sets what the game may do with the pages that hold a range. */
bool ctr_code_allow(u32 address, u32 size, u32 permission);

/* Writes memory that the game may only read, its code or its constants, or zeros when
   source is NULL. The range lies in one mapping, which has that permission. Neither the
   game nor the processor sees the change for sure until ctr_code_flush_caches. */
bool ctr_code_write(u32 address, const void *source, u32 size, u32 permission);

/* Writes back and empties the caches of data and instructions. */
void ctr_code_flush_caches(void);

#endif
