#ifndef RC3DS_ENDPOINT_H
#define RC3DS_ENDPOINT_H

#include "rc3ds/discovery.h"
#include "rc3ds/server.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define RC3DS_ENDPOINT_READ_CHUNK_SIZE 0x4000u
#define RC3DS_ENDPOINT_ANNOUNCE_INTERVAL_MS 2000u

/* What a device serves and where. The callbacks receive context; any but the security's
   may be NULL. connection_closed comes before the connection is gone: from then on nobody
   may answer its requests. */
typedef struct {
    uint32_t bind_address; /* host byte order, such as INADDR_ANY or INADDR_LOOPBACK */
    uint16_t port;         /* 0 chooses a free TCP port whose UDP twin is also free */
    rc3ds_identity identity;
    rc3ds_security security;
    const rc3ds_route *routes;
    size_t route_count;
    rc3ds_span name;
    void *context;
    uint64_t (*now_ms)(void *context); /* announces the card every 2 s when given */
    void (*connection_closed)(void *context);
    bool (*paused)(void *context); /* leaves further requests unread while true */
    rc3ds_lock answering;          /* as the server's */
    rc3ds_run_work run_large;      /* as the server's */
} rc3ds_endpoint_config;

/* One TCP client at a time on the port, and discovery over UDP on the same port number. */
typedef struct {
    rc3ds_endpoint_config config;
    rc3ds_server server;
    rc3ds_discover_response card;
    int listener;
    int discovery;
    int client;
    uint64_t next_announce_ms;
    atomic_uint heard;
    uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];
    uint8_t chunk[RC3DS_ENDPOINT_READ_CHUNK_SIZE];
    uint8_t datagram[RC3DS_DISCOVERY_DATAGRAM_SIZE];
} rc3ds_endpoint;

/* Returns false when nothing listens, or when the configuration cannot hold sessions: an
   endpoint never serves in clear. With a fixed port, discovery may still be off when its
   UDP socket could not be bound; see rc3ds_endpoint_discoverable. */
bool rc3ds_endpoint_open(rc3ds_endpoint *endpoint, const rc3ds_endpoint_config *config);

/* Waits up to timeout_ms, or forever when negative, then handles what arrived. */
void rc3ds_endpoint_step(rc3ds_endpoint *endpoint, int timeout_ms);

uint16_t rc3ds_endpoint_port(const rc3ds_endpoint *endpoint);
bool rc3ds_endpoint_discoverable(const rc3ds_endpoint *endpoint);
bool rc3ds_endpoint_connected(const rc3ds_endpoint *endpoint);

/* Counts what hosts sent so far, whoever they are. Any thread may ask. */
uint32_t rc3ds_endpoint_heard(const rc3ds_endpoint *endpoint);

void rc3ds_endpoint_close(rc3ds_endpoint *endpoint);

/* Closes as rc3ds_endpoint_close does, once the host has had its last replies: it ends the
   stream and waits up to wait_ms for the host to close its side. The reset that follows
   would otherwise discard replies still on their way over a slow link. */
void rc3ds_endpoint_close_after_replies(rc3ds_endpoint *endpoint, int wait_ms);

/* Long enough for a host a few round trips away; a host that keeps its side open costs this
   much on every exit. */
#define RC3DS_ENDPOINT_CLOSE_WAIT_MS 500

#endif
