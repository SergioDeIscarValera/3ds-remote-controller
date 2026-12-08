#include "rc3ds/ctr_console.h"

#include <3ds.h>

#define USER_NAME_BLOCK 0x000A0000
#define USER_NAME_BLOCK_SIZE 0x1C
#define USER_NAME_UNITS 10

uint64_t rc3ds_own_title_id(void)
{
    u64 title_id = 0;
    APT_GetProgramID(&title_id);
    return title_id;
}

size_t rc3ds_console_name(uint8_t *out, size_t capacity)
{
    u16 block[USER_NAME_BLOCK_SIZE / sizeof(u16)] = {0};

    if (R_FAILED(CFGU_GetConfigInfoBlk2(sizeof block, USER_NAME_BLOCK, block)))
        return 0;
    block[USER_NAME_UNITS] = 0;
    ssize_t written = utf16_to_utf8(out, block, capacity);
    if (written < 0)
        return 0;
    return (size_t)written < capacity ? (size_t)written : capacity;
}
