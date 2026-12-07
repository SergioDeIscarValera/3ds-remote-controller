#ifndef RC3DS_KEYS_H
#define RC3DS_KEYS_H

#include "rc3ds/pairings.h"
#include "rc3ds/server.h"

#include <stddef.h>
#include <stdint.h>

#define RC3DS_KEYS_ROOT_CAPACITY 512

/* Called with the keys as context, like every rc3ds_security callback. */
typedef void (*rc3ds_random_source)(void *context, uint8_t *out, size_t size);

/* The console's id and its pairings, as the agent keeps them on the SD card. */
typedef struct {
    char root[RC3DS_KEYS_ROOT_CAPACITY];
    rc3ds_random_source random;
    uint8_t console_id[RC3DS_CONSOLE_ID_SIZE];
    uint32_t console_id_length;
} rc3ds_keys;

/* root is "sdmc:" on the console. Reads the console's id now; the pairings are read at each
   session, so a host paired after the game started is accepted. */
void rc3ds_keys_init(rc3ds_keys *keys, const char *root, rc3ds_random_source random);

/* Empty while the console has no id, before its first pairing. */
rc3ds_span rc3ds_keys_console_id(const rc3ds_keys *keys);

rc3ds_security rc3ds_keys_security(rc3ds_keys *keys);

#endif
