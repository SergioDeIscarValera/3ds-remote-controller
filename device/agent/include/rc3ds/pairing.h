#ifndef RC3DS_PAIRING_H
#define RC3DS_PAIRING_H

#include "rc3ds/file_system.h"
#include "rc3ds/pairings.h"
#include "rc3ds/platform.h"
#include "rc3ds/server.h"

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_PAIRING_ROUTE_COUNT 2
#define RC3DS_PAIRING_ANSWER_MS 60000u
#define RC3DS_PAIR_PUBLIC_SIZE 32
#define RC3DS_PAIR_COMMITMENT_SIZE 32
#define RC3DS_PAIR_CODE_MODULUS 1000000u

typedef enum {
    RC3DS_PAIRING_IDLE,
    RC3DS_PAIRING_BEGUN,
    RC3DS_PAIRING_ASKING,
} rc3ds_pairing_stage;

typedef struct {
    const rc3ds_platform *platform;
    const rc3ds_file_system *files;
    rc3ds_pairing_stage stage;
    char host[RC3DS_PAIRING_HOST_CAPACITY + 1];
    uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE];
    uint8_t secret[RC3DS_PAIR_PUBLIC_SIZE];
    uint8_t console_public[RC3DS_PAIR_PUBLIC_SIZE];
    rc3ds_pairing pending;
    uint32_t code;
    uint32_t asked_at_ms;
    rc3ds_server *server;
    uint32_t request_id;
    uint8_t console_id[RC3DS_CONSOLE_ID_SIZE];
    bool has_console_id;
    rc3ds_route routes[RC3DS_PAIRING_ROUTE_COUNT];
} rc3ds_pairing_service;

void rc3ds_pair_commitment(const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                           uint8_t commitment[RC3DS_PAIR_COMMITMENT_SIZE]);

/* Six digits both sides show; the person compares them. */
uint32_t rc3ds_pair_code(const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                         const uint8_t console_public[RC3DS_PAIR_PUBLIC_SIZE]);

/* Derives the pairing key and id from the X25519 shared secret. Returns false when the
   secret is all zero, as it is when the other side's key was not a valid one. */
bool rc3ds_pair_derive(const uint8_t shared[RC3DS_PAIR_PUBLIC_SIZE],
                       const uint8_t host_public[RC3DS_PAIR_PUBLIC_SIZE],
                       const uint8_t console_public[RC3DS_PAIR_PUBLIC_SIZE],
                       uint8_t key[RC3DS_PAIRING_KEY_SIZE], uint8_t id[RC3DS_PAIRING_ID_SIZE]);

/* The platform and file system must outlive the service. */
void rc3ds_pairing_init(rc3ds_pairing_service *service, const rc3ds_platform *platform,
                        const rc3ds_file_system *files);

/* While the console waits for the person, gives the host's name, printable, and the code. */
bool rc3ds_pairing_question(const rc3ds_pairing_service *service, const char **host,
                            uint32_t *code);

/* The person's answer. Accepting keeps the pairing on the SD card, then replies. */
void rc3ds_pairing_answer(rc3ds_pairing_service *service, bool accepted);

/* Declines once RC3DS_PAIRING_ANSWER_MS have passed without an answer. */
void rc3ds_pairing_tick(rc3ds_pairing_service *service);

void rc3ds_pairing_connection_closed(rc3ds_pairing_service *service);

/* The console's id: read from the SD card, or made and kept there the first time. */
rc3ds_span rc3ds_pairing_console_id(rc3ds_pairing_service *service);

/* What the server needs to hold sessions with the hosts this console accepts. */
rc3ds_security rc3ds_pairing_security(rc3ds_pairing_service *service);

/* Deletes every pairing the console keeps. */
rc3ds_platform_result rc3ds_pairing_forget_all(const rc3ds_pairing_service *service);

#endif
