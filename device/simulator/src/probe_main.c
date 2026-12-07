#define _POSIX_C_SOURCE 200809L

#include "arguments.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/probe.h"

#include <netinet/in.h>
#include <stdio.h>

#define NAME "simulator"

/* A game that links the probe. It records "stop" in events.log and exits when stopped. */
static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_PROBE,
    .build = 0,
    .title_id = 0x000400000F3D5B00,
};

static void record(const char *directory, const char *event)
{
    char path[1024];
    snprintf(path, sizeof path, "%s/events.log", directory);
    FILE *log = fopen(path, "a");
    if (log == NULL)
        return;
    fprintf(log, "%s\n", event);
    fclose(log);
}

int main(int argc, char **argv)
{
    static rc3ds_probe probe;
    static rc3ds_endpoint endpoint;
    uint16_t port;
    const char *directory;
    if (!simulator_arguments(argc, argv, &port, &directory))
        return 2;

    rc3ds_probe_init(&probe);
    rc3ds_endpoint_config config = {
        .bind_address = INADDR_LOOPBACK,
        .port = port,
        .identity = IDENTITY,
        .routes = probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
    };
    if (!rc3ds_endpoint_open(&endpoint, &config) || !rc3ds_endpoint_discoverable(&endpoint)) {
        perror("listen");
        return 1;
    }
    printf("listening on 127.0.0.1:%u\n", rc3ds_endpoint_port(&endpoint));
    fflush(stdout);

    while (!rc3ds_probe_stop_requested(&probe))
        rc3ds_endpoint_step(&endpoint, -1);
    record(directory, "stop");
    rc3ds_endpoint_close(&endpoint);
    return 0;
}
