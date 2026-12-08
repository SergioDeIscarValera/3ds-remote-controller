#include "rc3ds/launch.h"

#define MAGIC 0x44334352u
#define MAGIC_SIZE 4u
#define FLAGS_OFFSET 12u

void rc3ds_launch_argument_write(uint64_t return_title_id, uint8_t flags,
                                 uint8_t out[RC3DS_LAUNCH_ARGUMENT_SIZE])
{
    for (size_t index = 0; index < MAGIC_SIZE; index++)
        out[index] = (uint8_t)(MAGIC >> (8u * index));
    for (size_t index = 0; index < sizeof return_title_id; index++)
        out[MAGIC_SIZE + index] = (uint8_t)(return_title_id >> (8u * index));
    out[FLAGS_OFFSET] = flags;
}

bool rc3ds_launch_argument_read(const uint8_t *argument, size_t length, uint64_t *return_title_id,
                                uint8_t *flags)
{
    uint32_t magic = 0;
    uint64_t title_id = 0;

    if (length < RC3DS_LAUNCH_ARGUMENT_SIZE)
        return false;
    for (size_t index = 0; index < MAGIC_SIZE; index++)
        magic |= (uint32_t)argument[index] << (8u * index);
    for (size_t index = 0; index < sizeof title_id; index++)
        title_id |= (uint64_t)argument[MAGIC_SIZE + index] << (8u * index);
    if (magic != MAGIC || title_id == 0)
        return false;
    *return_title_id = title_id;
    *flags = argument[FLAGS_OFFSET];
    return true;
}
