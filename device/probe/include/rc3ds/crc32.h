#ifndef RC3DS_CRC32_H
#define RC3DS_CRC32_H

#include <stddef.h>
#include <stdint.h>

/* The CRC-32 zlib computes. */
uint32_t rc3ds_crc32(const uint8_t *data, size_t size);

#endif
