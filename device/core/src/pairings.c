#include "rc3ds/pairings.h"

#include <string.h>

static const uint8_t MAGIC[4] = {'R', 'C', '3', 'P'};
enum { VERSION = 1, VERSION_OFFSET = 4, COUNT_OFFSET = 5 };

static void decode_record(const uint8_t *in, rc3ds_pairing *pairing)
{
    memcpy(pairing->id, in, RC3DS_PAIRING_ID_SIZE);
    in += RC3DS_PAIRING_ID_SIZE;
    memcpy(pairing->key, in, RC3DS_PAIRING_KEY_SIZE);
    in += RC3DS_PAIRING_KEY_SIZE;
    pairing->host_length = *in++;
    memcpy(pairing->host, in, RC3DS_PAIRING_HOST_CAPACITY);
}

static void encode_record(const rc3ds_pairing *pairing, uint8_t *out)
{
    memcpy(out, pairing->id, RC3DS_PAIRING_ID_SIZE);
    out += RC3DS_PAIRING_ID_SIZE;
    memcpy(out, pairing->key, RC3DS_PAIRING_KEY_SIZE);
    out += RC3DS_PAIRING_KEY_SIZE;
    *out++ = pairing->host_length;
    memset(out, 0, RC3DS_PAIRING_HOST_CAPACITY);
    memcpy(out, pairing->host, pairing->host_length);
}

bool rc3ds_pairings_decode(const uint8_t *data, size_t size, rc3ds_pairings *pairings)
{
    memset(pairings, 0, sizeof *pairings);
    if (size < RC3DS_PAIRINGS_HEADER_SIZE || memcmp(data, MAGIC, sizeof MAGIC) != 0 ||
        data[VERSION_OFFSET] != VERSION)
        return false;
    uint8_t count = data[COUNT_OFFSET];
    if (count > RC3DS_PAIRINGS_CAPACITY ||
        size != RC3DS_PAIRINGS_HEADER_SIZE + (size_t)count * RC3DS_PAIRING_RECORD_SIZE)
        return false;

    for (uint8_t index = 0; index < count; index++) {
        rc3ds_pairing *pairing = &pairings->entries[index];
        decode_record(data + RC3DS_PAIRINGS_HEADER_SIZE + index * RC3DS_PAIRING_RECORD_SIZE,
                      pairing);
        if (pairing->host_length > RC3DS_PAIRING_HOST_CAPACITY) {
            memset(pairings, 0, sizeof *pairings);
            return false;
        }
    }
    pairings->count = count;
    return true;
}

size_t rc3ds_pairings_encode(const rc3ds_pairings *pairings,
                             uint8_t out[RC3DS_PAIRINGS_FILE_CAPACITY])
{
    memcpy(out, MAGIC, sizeof MAGIC);
    out[VERSION_OFFSET] = VERSION;
    out[COUNT_OFFSET] = pairings->count;
    for (uint8_t index = 0; index < pairings->count; index++)
        encode_record(&pairings->entries[index],
                      out + RC3DS_PAIRINGS_HEADER_SIZE + index * RC3DS_PAIRING_RECORD_SIZE);
    return RC3DS_PAIRINGS_HEADER_SIZE + (size_t)pairings->count * RC3DS_PAIRING_RECORD_SIZE;
}

static void remove_at(rc3ds_pairings *pairings, uint8_t index)
{
    memmove(&pairings->entries[index], &pairings->entries[index + 1],
            (size_t)(pairings->count - index - 1) * sizeof pairings->entries[0]);
    pairings->count--;
}

void rc3ds_pairings_add(rc3ds_pairings *pairings, const rc3ds_pairing *pairing)
{
    const rc3ds_pairing *same = rc3ds_pairings_find(pairings, pairing->id);
    if (same != NULL)
        remove_at(pairings, (uint8_t)(same - pairings->entries));
    else if (pairings->count == RC3DS_PAIRINGS_CAPACITY)
        remove_at(pairings, 0);
    pairings->entries[pairings->count++] = *pairing;
}

const rc3ds_pairing *rc3ds_pairings_find(const rc3ds_pairings *pairings,
                                         const uint8_t id[RC3DS_PAIRING_ID_SIZE])
{
    for (uint8_t index = 0; index < pairings->count; index++) {
        if (memcmp(pairings->entries[index].id, id, RC3DS_PAIRING_ID_SIZE) == 0)
            return &pairings->entries[index];
    }
    return NULL;
}
