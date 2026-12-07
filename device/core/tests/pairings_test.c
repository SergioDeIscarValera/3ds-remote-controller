#include "check.h"
#include "rc3ds/pairings.h"

#include <string.h>

static rc3ds_pairing pairing_named(const char *host, uint8_t seed)
{
    rc3ds_pairing pairing;
    memset(&pairing, 0, sizeof pairing);
    memset(pairing.id, seed, sizeof pairing.id);
    memset(pairing.key, (uint8_t)(seed + 1), sizeof pairing.key);
    pairing.host_length = (uint8_t)strlen(host);
    memcpy(pairing.host, host, pairing.host_length);
    return pairing;
}

static void no_pairings_encode_as_a_bare_header(void)
{
    rc3ds_pairings pairings = {0};
    uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];

    CHECK(rc3ds_pairings_encode(&pairings, file) == 6);
    CHECK(memcmp(file, "RC3P\x01\x00", 6) == 0);
    CHECK(rc3ds_pairings_decode(file, 6, &pairings));
    CHECK(pairings.count == 0);
}

static void pairings_survive_a_round_trip(void)
{
    rc3ds_pairings pairings = {0}, decoded;
    uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];
    rc3ds_pairing laptop = pairing_named("laptop", 1);
    rc3ds_pairings_add(&pairings, &laptop);
    rc3ds_pairing desk = pairing_named("desk", 7);
    rc3ds_pairings_add(&pairings, &desk);

    size_t size = rc3ds_pairings_encode(&pairings, file);

    CHECK(size == 6 + 2 * RC3DS_PAIRING_RECORD_SIZE);
    CHECK(rc3ds_pairings_decode(file, size, &decoded));
    CHECK(decoded.count == 2);
    CHECK(memcmp(&decoded.entries[0], &laptop, sizeof laptop) == 0);
    CHECK(memcmp(&decoded.entries[1], &desk, sizeof desk) == 0);
}

static void a_file_that_does_not_parse_gives_no_pairings(void)
{
    rc3ds_pairings pairings = {0};
    uint8_t file[RC3DS_PAIRINGS_FILE_CAPACITY];
    rc3ds_pairing laptop = pairing_named("laptop", 1);
    rc3ds_pairings_add(&pairings, &laptop);
    size_t size = rc3ds_pairings_encode(&pairings, file);

    CHECK(!rc3ds_pairings_decode(file, size - 1, &pairings));
    CHECK(pairings.count == 0);
    CHECK(!rc3ds_pairings_decode(file, 3, &pairings));
    file[4] = 2;
    CHECK(!rc3ds_pairings_decode(file, size, &pairings));
    file[4] = 1;
    file[6 + RC3DS_PAIRING_ID_SIZE + RC3DS_PAIRING_KEY_SIZE] = RC3DS_PAIRING_HOST_CAPACITY + 1;
    CHECK(!rc3ds_pairings_decode(file, size, &pairings));
    CHECK(pairings.count == 0);
    file[0] = 'X';
    CHECK(!rc3ds_pairings_decode(file, size, &pairings));
}

static void pairing_again_replaces_the_same_id(void)
{
    rc3ds_pairings pairings = {0};
    rc3ds_pairing first = pairing_named("laptop", 1);
    rc3ds_pairing other = pairing_named("desk", 5);
    rc3ds_pairing again = pairing_named("renamed", 1);
    rc3ds_pairings_add(&pairings, &first);
    rc3ds_pairings_add(&pairings, &other);

    rc3ds_pairings_add(&pairings, &again);

    CHECK(pairings.count == 2);
    CHECK(memcmp(rc3ds_pairings_find(&pairings, again.id), &again, sizeof again) == 0);
    CHECK(pairings.entries[1].host_length == 7);
}

static void a_full_list_drops_the_oldest(void)
{
    rc3ds_pairings pairings = {0};
    for (uint8_t seed = 0; seed < RC3DS_PAIRINGS_CAPACITY; seed++) {
        rc3ds_pairing pairing = pairing_named("host", (uint8_t)(seed * 2));
        rc3ds_pairings_add(&pairings, &pairing);
    }
    rc3ds_pairing newest = pairing_named("newest", 100);
    rc3ds_pairing oldest = pairing_named("host", 0);
    rc3ds_pairing second = pairing_named("host", 2);

    rc3ds_pairings_add(&pairings, &newest);

    CHECK(pairings.count == RC3DS_PAIRINGS_CAPACITY);
    CHECK(rc3ds_pairings_find(&pairings, oldest.id) == NULL);
    CHECK(rc3ds_pairings_find(&pairings, second.id) == &pairings.entries[0]);
    CHECK(rc3ds_pairings_find(&pairings, newest.id) ==
          &pairings.entries[RC3DS_PAIRINGS_CAPACITY - 1]);
}

int main(void)
{
    RUN(no_pairings_encode_as_a_bare_header);
    RUN(pairings_survive_a_round_trip);
    RUN(a_file_that_does_not_parse_gives_no_pairings);
    RUN(pairing_again_replaces_the_same_id);
    RUN(a_full_list_drops_the_oldest);
    return check_failures == 0 ? 0 : 1;
}
