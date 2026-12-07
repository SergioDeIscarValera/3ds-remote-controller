#ifndef RC3DS_PAIRINGS_H
#define RC3DS_PAIRINGS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Where the agent keeps the console's id and the pairings, and the probe reads them. */
#define RC3DS_PAIRING_DIRECTORY "/3ds/rc3ds"
#define RC3DS_PAIRINGS_PATH RC3DS_PAIRING_DIRECTORY "/pairings"
#define RC3DS_CONSOLE_ID_PATH RC3DS_PAIRING_DIRECTORY "/console.id"
#define RC3DS_CONSOLE_ID_SIZE 16

#define RC3DS_PAIRING_ID_SIZE 16
#define RC3DS_PAIRING_KEY_SIZE 32
#define RC3DS_PAIRING_HOST_CAPACITY 32
#define RC3DS_PAIRINGS_CAPACITY 16
#define RC3DS_PAIRINGS_HEADER_SIZE 6
#define RC3DS_PAIRING_RECORD_SIZE                                                                  \
    (RC3DS_PAIRING_ID_SIZE + RC3DS_PAIRING_KEY_SIZE + 1 + RC3DS_PAIRING_HOST_CAPACITY)
#define RC3DS_PAIRINGS_FILE_CAPACITY                                                               \
    (RC3DS_PAIRINGS_HEADER_SIZE + RC3DS_PAIRINGS_CAPACITY * RC3DS_PAIRING_RECORD_SIZE)

typedef struct {
    uint8_t id[RC3DS_PAIRING_ID_SIZE];
    uint8_t key[RC3DS_PAIRING_KEY_SIZE];
    uint8_t host_length;
    char host[RC3DS_PAIRING_HOST_CAPACITY];
} rc3ds_pairing;

/* The hosts a console accepts, oldest first. */
typedef struct {
    uint8_t count;
    rc3ds_pairing entries[RC3DS_PAIRINGS_CAPACITY];
} rc3ds_pairings;

/* The file is "RC3P", a version byte, a count byte, then count records of id, key, host
   length and host, padded to its capacity. Returns false, with no pairings, on anything else. */
bool rc3ds_pairings_decode(const uint8_t *data, size_t size, rc3ds_pairings *pairings);

/* Returns the number of bytes written, at most RC3DS_PAIRINGS_FILE_CAPACITY. */
size_t rc3ds_pairings_encode(const rc3ds_pairings *pairings,
                             uint8_t out[RC3DS_PAIRINGS_FILE_CAPACITY]);

/* Replaces the pairing with the same id, or appends it, dropping the oldest when full. */
void rc3ds_pairings_add(rc3ds_pairings *pairings, const rc3ds_pairing *pairing);

const rc3ds_pairing *rc3ds_pairings_find(const rc3ds_pairings *pairings,
                                         const uint8_t id[RC3DS_PAIRING_ID_SIZE]);

#endif
