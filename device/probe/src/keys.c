#include "rc3ds/keys.h"

#include "monocypher.h"

#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

enum { PATH_CAPACITY = RC3DS_KEYS_ROOT_CAPACITY + 32 };

static size_t read_up_to(int file, uint8_t *out, size_t capacity)
{
    size_t size = 0;
    while (size < capacity) {
        ssize_t got = read(file, out + size, capacity - size);
        if (got <= 0)
            break;
        size += (size_t)got;
    }
    return size;
}

/* Without a FILE, whose buffer comes from the game's heap: a game that crashed inside malloc
   holds it for good. */
static size_t read_whole(const rc3ds_keys *keys, const char *name, uint8_t *out, size_t capacity)
{
    char path[PATH_CAPACITY];
    uint8_t more;
    snprintf(path, sizeof path, "%s%s", keys->root, name);
    int file = open(path, O_RDONLY);
    if (file < 0)
        return 0;
    size_t size = read_up_to(file, out, capacity);
    bool whole = read_up_to(file, &more, sizeof more) == 0;
    close(file);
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

rc3ds_security rc3ds_keys_security(rc3ds_keys *keys)
{
    return (rc3ds_security){keys, find_key, keys->random};
}
