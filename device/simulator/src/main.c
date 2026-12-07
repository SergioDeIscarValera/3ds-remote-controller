#define _POSIX_C_SOURCE 200809L

#include "posix_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/discovery.h"
#include "rc3ds/messages.h"
#include "stdio_file_system.h"

#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

enum {
    READ_CHUNK_SIZE = 4096,
    SIMULATOR_BUILD = 0,
    NO_SOCKET = -1,
    PORT_ATTEMPTS = 16,
    SD_MODE = 0755
};

#define NAME "simulator"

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

typedef struct {
    rc3ds_agent agent;
    rc3ds_server server;
    rc3ds_discover_response card;
    int listener;
    int discovery;
    int client;
} simulator;

static uint8_t discovery_reply[RC3DS_DISCOVERY_DATAGRAM_SIZE];

static void accept_client(simulator *sim)
{
    rc3ds_server_config config = {
        .identity = IDENTITY,
        .routes = sim->agent.routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .write = write_all,
        .write_context = &sim->client,
        .incoming = incoming,
        .outgoing = outgoing,
    };

    sim->client = accept(sim->listener, NULL, NULL);
    if (sim->client >= 0)
        rc3ds_server_init(&sim->server, &config);
}

static void serve_client(simulator *sim)
{
    uint8_t chunk[READ_CHUNK_SIZE];
    ssize_t received = recv(sim->client, chunk, sizeof chunk, 0);

    if (received > 0 && rc3ds_server_feed(&sim->server, chunk, (size_t)received))
        return;
    rc3ds_agent_connection_closed(&sim->agent);
    close(sim->client);
    sim->client = NO_SOCKET;
}

static void answer_discovery(simulator *sim)
{
    uint8_t datagram[RC3DS_FRAME_HEADER_SIZE + 1];
    struct sockaddr_in sender;
    socklen_t sender_length = sizeof sender;
    ssize_t received = recvfrom(sim->discovery, datagram, sizeof datagram, 0,
                                (struct sockaddr *)&sender, &sender_length);
    size_t length;

    if (received <= 0)
        return;
    length = rc3ds_discovery_answer(&sim->card, datagram, (size_t)received, discovery_reply);
    if (length > 0)
        sendto(sim->discovery, discovery_reply, length, 0, (struct sockaddr *)&sender,
               sender_length);
}

static int open_on_loopback(int type, uint16_t port)
{
    struct sockaddr_in address = {
        .sin_family = AF_INET,
        .sin_port = htons(port),
        .sin_addr.s_addr = htonl(INADDR_LOOPBACK),
    };
    int reuse = 1;
    int opened = socket(AF_INET, type, 0);

    if (opened < 0)
        return NO_SOCKET;
    setsockopt(opened, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof reuse);
    if (bind(opened, (struct sockaddr *)&address, sizeof address) < 0 ||
        (type == SOCK_STREAM && listen(opened, 1) < 0)) {
        close(opened);
        return NO_SOCKET;
    }
    return opened;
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

/* A port of 0 lets the system choose; the UDP twin of its choice may be taken, so choose again. */
static bool open_sockets(simulator *sim, uint16_t port)
{
    for (int attempt = 0; attempt < PORT_ATTEMPTS; attempt++) {
        sim->listener = open_on_loopback(SOCK_STREAM, port);
        if (sim->listener == NO_SOCKET)
            return false;
        sim->discovery = open_on_loopback(SOCK_DGRAM, bound_port(sim->listener));
        if (sim->discovery != NO_SOCKET)
            return true;
        close(sim->listener);
        sim->listener = NO_SOCKET;
        if (port != 0)
            return false;
    }
    return false;
}

static void run(simulator *sim)
{
    for (;;) {
        struct pollfd watched[] = {
            {.fd = sim->client == NO_SOCKET ? sim->listener : NO_SOCKET, .events = POLLIN},
            {.fd = sim->discovery, .events = POLLIN},
            {.fd = sim->client, .events = POLLIN},
        };
        if (poll(watched, sizeof watched / sizeof watched[0], -1) < 0) {
            if (errno == EINTR)
                continue;
            perror("poll");
            return;
        }
        if (watched[1].revents)
            answer_discovery(sim);
        if (watched[2].revents)
            serve_client(sim);
        else if (watched[0].revents)
            accept_client(sim);
    }
}

int main(int argc, char **argv)
{
    static simulator sim = {.listener = NO_SOCKET, .discovery = NO_SOCKET, .client = NO_SOCKET};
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
    rc3ds_agent_init(&sim.agent, &platform, &files);

    if (!open_sockets(&sim, port)) {
        perror("listen");
        return 1;
    }
    sim.card = (rc3ds_discover_response){
        .role = IDENTITY.role,
        .build = IDENTITY.build,
        .title_id = IDENTITY.title_id,
        .port = bound_port(sim.listener),
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
    };
    printf("listening on 127.0.0.1:%u\n", sim.card.port);
    fflush(stdout);

    run(&sim);
    return 1;
}
