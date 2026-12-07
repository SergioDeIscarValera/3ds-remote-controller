#define _POSIX_C_SOURCE 200809L

#include "posix_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/endpoint.h"
#include "stdio_file_system.h"

#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>

enum { SIMULATOR_BUILD = 0, SD_MODE = 0755 };

#define NAME "simulator"

static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_AGENT,
    .build = SIMULATOR_BUILD,
    .title_id = 0x000400000F3D5A00,
    .features = 0,
};

static bool parse_port(const char *text, uint16_t *port)
{
    char *end = NULL;
    unsigned long value = strtoul(text, &end, 10);
    if (*text == '\0' || *end != '\0' || value > UINT16_MAX)
        return false;
    *port = (uint16_t)value;
    return true;
}

static void connection_closed(void *context)
{
    rc3ds_agent_connection_closed(context);
}

int main(int argc, char **argv)
{
    static rc3ds_agent agent;
    static rc3ds_endpoint endpoint;
    uint16_t port = 0;
    if (argc > 3 || (argc >= 2 && !parse_port(argv[1], &port))) {
        fprintf(stderr, "usage: %s [port [state-directory]]\n", argv[0]);
        return 2;
    }

    posix_platform_state state = {.directory = argc == 3 ? argv[2] : "."};
    rc3ds_platform platform = posix_platform(&state);
    static char sd_root[RC3DS_STDIO_ROOT_MAX_LENGTH];
    snprintf(sd_root, sizeof sd_root, "%s/sd", state.directory);
    mkdir(sd_root, SD_MODE);
    static rc3ds_stdio_files sd = {.root = sd_root};
    rc3ds_file_system files = rc3ds_stdio_file_system(&sd);
    rc3ds_agent_init(&agent, &platform, &files);

    rc3ds_endpoint_config config = {
        .bind_address = INADDR_LOOPBACK,
        .port = port,
        .identity = IDENTITY,
        .routes = agent.routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
        .context = &agent,
        .connection_closed = connection_closed,
    };
    if (!rc3ds_endpoint_open(&endpoint, &config) || !rc3ds_endpoint_discoverable(&endpoint)) {
        perror("listen");
        return 1;
    }
    printf("listening on 127.0.0.1:%u\n", rc3ds_endpoint_port(&endpoint));
    fflush(stdout);

    for (;;)
        rc3ds_endpoint_step(&endpoint, -1);
}
