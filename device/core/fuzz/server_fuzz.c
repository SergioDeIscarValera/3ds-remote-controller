#include "rc3ds/server.h"

#include <string.h>

enum { ECHO_TYPE = 100, LARGEST_CHUNK = 64 };

typedef struct {
    rc3ds_span rest;
} echo_message;

static const rc3ds_field ECHO_FIELDS[] = {{RC3DS_FIELD_REST, 0}};
static const rc3ds_layout ECHO_LAYOUT = {ECHO_TYPE, 1, ECHO_FIELDS};

static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];

static bool discard(void *context, const uint8_t *data, size_t size)
{
    (void)context;
    (void)data;
    (void)size;
    return true;
}

static void echo(void *context, const rc3ds_request *request)
{
    echo_message message;
    (void)context;
    if (rc3ds_request_decode(request, &ECHO_LAYOUT, &message))
        rc3ds_request_reply(request, &ECHO_LAYOUT, &message);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static const rc3ds_route routes[] = {{ECHO_TYPE, echo, NULL}};
    rc3ds_server server;
    rc3ds_server_config config = {
        .routes = routes,
        .route_count = 1,
        .write = discard,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    size_t offset = 0;

    rc3ds_server_init(&server, &config);
    while (offset < size) {
        size_t chunk = 1 + data[offset] % LARGEST_CHUNK;
        if (chunk > size - offset)
            chunk = size - offset;
        if (!rc3ds_server_feed(&server, data + offset, chunk))
            break;
        offset += chunk;
    }
    return 0;
}
