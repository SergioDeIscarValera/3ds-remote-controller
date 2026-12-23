#ifndef RC3DS_SERVER_H
#define RC3DS_SERVER_H

#include "rc3ds/lock.h"
#include "rc3ds/message.h"
#include "rc3ds/receiver.h"
#include "rc3ds/session.h"

#include <stdbool.h>
#include <stddef.h>

#define RC3DS_SERVER_INCOMING_SIZE RC3DS_FRAME_MAX_WIRE_PAYLOAD
#define RC3DS_SERVER_OUTGOING_SIZE (RC3DS_FRAME_HEADER_SIZE + RC3DS_FRAME_MAX_WIRE_PAYLOAD)

typedef struct rc3ds_server rc3ds_server;

typedef struct {
    rc3ds_server *server;
    uint16_t type;
    uint32_t id;
    const uint8_t *payload;
    size_t length;
} rc3ds_request;

typedef void (*rc3ds_request_handler)(void *context, const rc3ds_request *request);

typedef struct {
    uint16_t type;
    rc3ds_request_handler handle;
    void *context;
} rc3ds_route;

typedef bool (*rc3ds_write)(void *context, const uint8_t *data, size_t size);

typedef void (*rc3ds_run_work)(void (*work)(void *context), void *context);

typedef struct {
    uint8_t role;
    uint32_t build;
    uint64_t title_id;
    uint32_t features;
    /* Empty until the console has one; the bytes must outlive every server given it. */
    rc3ds_span console_id;
} rc3ds_identity;

/* What a server needs to hold sessions: the keys of the paired hosts and randomness. */
typedef struct {
    void *context;
    /* Copies the key of the given pairing id and returns true, or returns false. */
    bool (*find_key)(void *context, const uint8_t id[RC3DS_PAIRING_ID_SIZE],
                     uint8_t key[RC3DS_PAIRING_KEY_SIZE]);
    void (*random)(void *context, uint8_t *out, size_t size);
} rc3ds_security;

typedef struct {
    rc3ds_identity identity;
    /* Without find_key the server serves every request in clear, as the handlers' tests do.
       With it, only hello, pairing and the session's own requests come before a session,
       and every frame after one is sealed. */
    rc3ds_security security;
    const rc3ds_route *routes;
    size_t route_count;
    rc3ds_write write;
    void *write_context;
    /* For a server whose requests are answered from more than one thread. */
    rc3ds_lock answering;
    /* Runs work, which seals or opens a large frame, and returns once it is done; NULL for a
       server that has nothing better to do meanwhile. */
    rc3ds_run_work run_large;
    uint8_t *incoming;
    uint8_t *outgoing;
} rc3ds_server_config;

typedef enum {
    RC3DS_SERVER_PLAIN,
    RC3DS_SERVER_PROVING,
    RC3DS_SERVER_SEALED,
} rc3ds_server_stage;

struct rc3ds_server {
    rc3ds_server_config config;
    rc3ds_receiver receiver;
    bool closed;
    rc3ds_server_stage stage;
    rc3ds_session_secrets secrets;
    rc3ds_session session;
};

/* incoming must hold RC3DS_SERVER_INCOMING_SIZE bytes and outgoing
   RC3DS_SERVER_OUTGOING_SIZE; both, and the routes, must outlive the server. */
void rc3ds_server_init(rc3ds_server *server, const rc3ds_server_config *config);

/* Returns false once the connection must be closed. */
bool rc3ds_server_feed(rc3ds_server *server, const uint8_t *data, size_t size);

/* Wipes the session's keys; call it when the connection ends. */
void rc3ds_server_end(rc3ds_server *server);

/* Replies with a malformed_payload error and returns false when the payload does not decode. */
bool rc3ds_request_decode(const rc3ds_request *request, const rc3ds_layout *layout, void *message);

void rc3ds_request_reply(const rc3ds_request *request, const rc3ds_layout *layout,
                         const void *message);

void rc3ds_request_fail(const rc3ds_request *request, uint16_t error_code, const char *detail);

/* Replies with operation_failed, carrying the platform's own result code. */
void rc3ds_request_fail_platform(const rc3ds_request *request, uint32_t platform_result,
                                 const char *detail);

#endif
