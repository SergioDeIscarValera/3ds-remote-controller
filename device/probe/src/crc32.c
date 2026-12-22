#include "rc3ds/crc32.h"

#define POLYNOMIAL 0xEDB88320u
#define ENTRIES 256u

static void fill(uint32_t table[ENTRIES])
{
    for (uint32_t value = 0; value < ENTRIES; value++) {
        uint32_t remainder = value;
        for (int bit = 0; bit < 8; bit++)
            remainder = remainder & 1u ? (remainder >> 1) ^ POLYNOMIAL : remainder >> 1;
        table[value] = remainder;
    }
}

uint32_t rc3ds_crc32(const uint8_t *data, size_t size)
{
    static uint32_t table[ENTRIES];
    uint32_t crc = 0xFFFFFFFFu;

    if (table[1] == 0)
        fill(table);
    for (size_t index = 0; index < size; index++)
        crc = (crc >> 8) ^ table[(crc ^ data[index]) & 0xFFu];
    return ~crc;
}
