#define _POSIX_C_SOURCE 200809L

#include "posix_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/messages.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>

enum { READ_CHUNK_SIZE = 4096, SIMULATOR_BUILD = 0 };

static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_AGENT,
    .build = SIMULATOR_BUILD,
    .title_id = 0x000400000F3D5A00,
    .features = 0,
};

static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];

static bool write_all(void *context, const uint8_t *data, size_t size)
{
    int client = *(int *)context;
    while (size > 0) {
        ssize_t sent = send(client, data, size, MSG_NOSIGNAL);
        if (sent <= 0)
            return false;
        data += sent;
        size -= (size_t)sent;
    }
    return true;
}

static void serve(int client, rc3ds_agent *agent)
{
    rc3ds_server server;
    rc3ds_server_config config = {
        .identity = IDENTITY,
        .routes = agent->routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .write = write_all,
        .write_context = &client,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    uint8_t chunk[READ_CHUNK_SIZE];

    rc3ds_server_init(&server, &config);
    for (;;) {
        ssize_t received = recv(client, chunk, sizeof chunk, 0);
        if (received <= 0 || !rc3ds_server_feed(&server, chunk, (size_t)received))
            break;
    }
    rc3ds_agent_connection_closed(agent);
}

static int listen_on_loopback(uint16_t port)
{
    struct sockaddr_in address = {
        .sin_family = AF_INET,
        .sin_port = htons(port),
        .sin_addr.s_addr = htonl(INADDR_LOOPBACK),
    };
    int reuse = 1;
    int listener = socket(AF_INET, SOCK_STREAM, 0);

    if (listener < 0)
        return -1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);
    if (bind(listener, (struct sockaddr *)&address, sizeof address) < 0 ||
        listen(listener, 1) < 0) {
        close(listener);
        return -1;
    }
    return listener;
}

static uint16_t bound_port(int listener)
{
    struct sockaddr_in address;
    socklen_t length = sizeof address;
    if (getsockname(listener, (struct sockaddr *)&address, &length) < 0)
        return 0;
    return ntohs(address.sin_port);
}

static bool parse_port(const char *text, uint16_t *port)
{
    char *end = NULL;
    unsigned long value = strtoul(text, &end, 10);
    if (*text == '\0' || *end != '\0' || value > UINT16_MAX)
        return false;
    *port = (uint16_t)value;
    return true;
}

int main(int argc, char **argv)
{
    uint16_t port = 0;
    if (argc > 3 || (argc >= 2 && !parse_port(argv[1], &port))) {
        fprintf(stderr, "usage: %s [port [state-directory]]\n", argv[0]);
        return 2;
    }

    posix_platform_state state = {.directory = argc == 3 ? argv[2] : "."};
    rc3ds_platform platform = posix_platform(&state);
    rc3ds_agent agent;
    rc3ds_agent_init(&agent, &platform);

    int listener = listen_on_loopback(port);
    if (listener < 0) {
        perror("listen");
        return 1;
    }
    printf("listening on 127.0.0.1:%u\n", bound_port(listener));
    fflush(stdout);

    for (;;) {
        int client = accept(listener, NULL, NULL);
        if (client < 0) {
            if (errno == EINTR)
                continue;
            perror("accept");
            return 1;
        }
        serve(client, &agent);
        close(client);
    }
}
