#define _POSIX_C_SOURCE 200809L

#include "check.h"
#include "rc3ds/keys.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static char root[64];

static void counting_random(void *context, uint8_t *out, size_t size)
{
    (void)context;
    for (size_t index = 0; index < size; index++)
        out[index] = (uint8_t)(index + 1);
}

static void write_file(const char *name, const uint8_t *data, size_t size)
{
    char path[256];
    snprintf(path, sizeof path, "%s%s", root, name);
    FILE *file = fopen(path, "wb");
    fwrite(data, 1, size, file);
    fclose(file);
}

static void remove_file(const char *name)
{
    char path[256];
    snprintf(path, sizeof path, "%s%s", root, name);
    remove(path);
}

static void make_card(void)
{
    char path[256];
    snprintf(root, sizeof root, "/tmp/rc3ds-keys-XXXXXX");
    CHECK(mkdtemp(root) != NULL);
    snprintf(path, sizeof path, "%s/3ds", root);
    mkdir(path, 0700);
    snprintf(path, sizeof path, "%s%s", root, RC3DS_PAIRING_DIRECTORY);
    mkdir(path, 0700);
}

static void remove_card(void)
{
    char path[256];
    snprintf(path, sizeof path, "%s%s", root, RC3DS_PAIRING_DIRECTORY);
    CHECK(rmdir(path) == 0);
    snprintf(path, sizeof path, "%s/3ds", root);
    CHECK(rmdir(path) == 0);
    CHECK(rmdir(root) == 0);
}

static rc3ds_pairing pairing_with(uint8_t seed)
{
    rc3ds_pairing pairing;
    memset(&pairing, 0, sizeof pairing);
    memset(pairing.id, seed, sizeof pairing.id);
    memset(pairing.key, seed + 1, sizeof pairing.key);
    return pairing;
}

static void the_console_id_is_read_when_the_game_starts(void)
{
    rc3ds_keys keys;
    make_card();
    rc3ds_keys_init(&keys, root, counting_random);
    CHECK(rc3ds_keys_console_id(&keys).length == 0);

    write_file(RC3DS_CONSOLE_ID_PATH, (const uint8_t *)"0123456789abcdef", 16);
    rc3ds_keys_init(&keys, root, counting_random);
    rc3ds_span id = rc3ds_keys_console_id(&keys);
    CHECK(id.length == 16 && memcmp(id.data, "0123456789abcdef", 16) == 0);

    write_file(RC3DS_CONSOLE_ID_PATH, (const uint8_t *)"0123456789abcdefX", 17);
    rc3ds_keys_init(&keys, root, counting_random);
    CHECK(rc3ds_keys_console_id(&keys).length == 0);
    remove_file(RC3DS_CONSOLE_ID_PATH);
    remove_card();
}

static void keys_come_from_the_pairings_at_each_session(void)
{
    rc3ds_keys keys;
    rc3ds_pairings pairings = {0};
    uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY], key[RC3DS_PAIRING_KEY_SIZE];
    rc3ds_pairing first = pairing_with(1), later = pairing_with(7);
    make_card();
    rc3ds_keys_init(&keys, root, counting_random);
    rc3ds_security security = rc3ds_keys_security(&keys);
    CHECK(!security.find_key(security.context, first.id, key));

    rc3ds_pairings_add(&pairings, &first);
    write_file(RC3DS_PAIRINGS_PATH, file, rc3ds_pairings_encode(&pairings, file));
    CHECK(security.find_key(security.context, first.id, key));
    CHECK(memcmp(key, first.key, sizeof key) == 0);
    CHECK(!security.find_key(security.context, later.id, key));

    rc3ds_pairings_add(&pairings, &later);
    write_file(RC3DS_PAIRINGS_PATH, file, rc3ds_pairings_encode(&pairings, file));
    CHECK(security.find_key(security.context, later.id, key));
    CHECK(memcmp(key, later.key, sizeof key) == 0);

    remove_file(RC3DS_PAIRINGS_PATH);
    CHECK(!security.find_key(security.context, first.id, key));
    write_file(RC3DS_PAIRINGS_PATH, (const uint8_t *)"garbage", 7);
    CHECK(!security.find_key(security.context, first.id, key));
    remove_file(RC3DS_PAIRINGS_PATH);
    remove_card();
}

static void nonces_come_from_the_random_source(void)
{
    rc3ds_keys keys;
    uint8_t nonce[3];
    make_card();
    rc3ds_keys_init(&keys, root, counting_random);
    rc3ds_security security = rc3ds_keys_security(&keys);

    security.random(security.context, nonce, sizeof nonce);

    CHECK(memcmp(nonce, "\1\2\3", 3) == 0);
    remove_card();
}

int main(void)
{
    RUN(the_console_id_is_read_when_the_game_starts);
    RUN(keys_come_from_the_pairings_at_each_session);
    RUN(nonces_come_from_the_random_source);
    return check_failures == 0 ? 0 : 1;
}
