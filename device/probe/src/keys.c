#include "rc3ds/keys.h"

#include "monocypher.h"

#include <stdio.h>
#include <string.h>

enum { PATH_CAPACITY = RC3DS_KEYS_ROOT_CAPACITY + 32 };

static size_t read_whole(const rc3ds_keys *keys, const char *name, uint8_t *out, size_t capacity)
{
    char path[PATH_CAPACITY];
    snprintf(path, sizeof path, "%s%s", keys->root, name);
    FILE *file = fopen(path, "rb");
    if (file == NULL)
        return 0;
    size_t size = fread(out, 1, capacity, file);
    bool whole = size < capacity || fgetc(file) == EOF;
    fclose(file);
    return whole ? size : 0;
}

void rc3ds_keys_init(rc3ds_keys *keys, const char *root, rc3ds_random_source random)
{
    memset(keys, 0, sizeof *keys);
    snprintf(keys->root, sizeof keys->root, "%s", root);
    keys->random = random;
    if (read_whole(keys, RC3DS_CONSOLE_ID_PATH, keys->console_id, sizeof keys->console_id) ==
        RC3DS_CONSOLE_ID_SIZE)
        keys->console_id_length = RC3DS_CONSOLE_ID_SIZE;
}

rc3ds_span rc3ds_keys_console_id(const rc3ds_keys *keys)
{
    return (rc3ds_span){keys->console_id, keys->console_id_length};
}

static bool find_key(void *context, const uint8_t id[RC3DS_PAIRING_ID_SIZE],
                     uint8_t key[RC3DS_PAIRING_KEY_SIZE])
{
    static uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];
    static rc3ds_pairings pairings;
    size_t size = read_whole(context, RC3DS_PAIRINGS_PATH, file, sizeof file);
    rc3ds_pairings_decode(file, size, &pairings);
    const rc3ds_pairing *found = rc3ds_pairings_find(&pairings, id);
    if (found != NULL)
        memcpy(key, found->key, RC3DS_PAIRING_KEY_SIZE);
    crypto_wipe(file, sizeof file);
    crypto_wipe(&pairings, sizeof pairings);
    return found != NULL;
}

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    ((const rc3ds_keys *)context)->random(out, size);
}

rc3ds_security rc3ds_keys_security(rc3ds_keys *keys)
{
    return (rc3ds_security){keys, find_key, random_bytes};
}
