#ifndef RC3DS_LAUNCH_H
#define RC3DS_LAUNCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_LAUNCH_ARGUMENT_SIZE 13u
#define RC3DS_LAUNCH_PAUSED 0x01u
/* The agent launches the build of itself it has just installed. */
#define RC3DS_LAUNCH_UPDATED 0x02u

/* What the agent hands a title it launches: a magic number, the title id to
   return to, both little-endian, then flags. The magic tells it apart from a
   cold boot, which also reports a deliver argument as received. An agent that
   predates the flags leaves their byte zero. */
void rc3ds_launch_argument_write(uint64_t return_title_id, uint8_t flags,
                                 uint8_t out[RC3DS_LAUNCH_ARGUMENT_SIZE]);

/* Returns false when the argument does not come from the agent. */
bool rc3ds_launch_argument_read(const uint8_t *argument, size_t length, uint64_t *return_title_id,
                                uint8_t *flags);

#endif
