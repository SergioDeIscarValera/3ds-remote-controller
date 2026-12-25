#include "rc3ds/endpoint.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#define NO_SOCKET (-1)
#define PORT_ATTEMPTS 16
#define READS_PER_STEP 8
#define WATCHED_SOCKETS 3
#define CLOSE_POLL_MS 10

static bool write_all(void *context, const uint8_t *data, size_t size)
{
    int client = *(const int *)context;
    while (size > 0) {
        ssize_t sent = send(client, data, size, MSG_NOSIGNAL);
        if (sent <= 0)
            return false;
        data += sent;
        size -= (size_t)sent;
    }
    return true;
}

static void close_socket(int *descriptor)
{
    if (*descriptor == NO_SOCKET)
        return;
    close(*descriptor);
    *descriptor = NO_SOCKET;
}

static int open_socket(int type, uint32_t address, uint16_t port)
{
    struct sockaddr_in bound = {
        .sin_family = AF_INET,
        .sin_port = htons(port),
        .sin_addr.s_addr = htonl(address),
    };
    int enabled = 1;
    int opened = socket(AF_INET, type, 0);

    if (opened < 0)
        return NO_SOCKET;
    setsockopt(opened, SOL_SOCKET, SO_REUSEADDR, &enabled, sizeof enabled);
    if (type == SOCK_DGRAM)
        setsockopt(opened, SOL_SOCKET, SO_BROADCAST, &enabled, sizeof enabled);
    if (bind(opened, (struct sockaddr *)&bound, sizeof bound) < 0 ||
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

/* A port chosen by the system may have its UDP twin taken, so choose again. */
static bool open_sockets(rc3ds_endpoint *endpoint)
{
    const rc3ds_endpoint_config *config = &endpoint->config;

    for (int attempt = 0; attempt < PORT_ATTEMPTS; attempt++) {
        endpoint->listener = open_socket(SOCK_STREAM, config->bind_address, config->port);
        if (endpoint->listener == NO_SOCKET)
            return false;
        endpoint->discovery =
            open_socket(SOCK_DGRAM, config->bind_address, bound_port(endpoint->listener));
        if (endpoint->discovery != NO_SOCKET || config->port != 0)
            return true;
        close_socket(&endpoint->listener);
    }
    return false;
}

static void accept_client(rc3ds_endpoint *endpoint)
{
    rc3ds_server_config server = {
        .identity = endpoint->config.identity,
        .security = endpoint->config.security,
        .routes = endpoint->config.routes,
        .route_count = endpoint->config.route_count,
        .write = write_all,
        .write_context = &endpoint->client,
        .answering = endpoint->config.answering,
        .run_large = endpoint->config.run_large,
        .incoming = endpoint->incoming,
        .outgoing = endpoint->outgoing,
    };

    atomic_fetch_add(&endpoint->heard, 1);
    endpoint->client = accept(endpoint->listener, NULL, NULL);
    if (endpoint->client < 0) {
        endpoint->client = NO_SOCKET;
        return;
    }
    int enabled = 1;
    /* Otherwise the end of a longer reply waits for the host to acknowledge its start. */
    setsockopt(endpoint->client, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof enabled);
    rc3ds_server_init(&endpoint->server, &server);
}

/* Resets the connection instead of closing it gracefully: the console's socket
   service otherwise waits for the host to close its side before a title can exit. */
static void drop_client(rc3ds_endpoint *endpoint)
{
    struct linger reset = {.l_onoff = 1, .l_linger = 0};

    if (endpoint->config.connection_closed != NULL)
        endpoint->config.connection_closed(endpoint->config.context);
    rc3ds_server_end(&endpoint->server);
    setsockopt(endpoint->client, SOL_SOCKET, SO_LINGER, &reset, sizeof reset);
    shutdown(endpoint->client, SHUT_RDWR);
    close_socket(&endpoint->client);
}

static bool is_paused(const rc3ds_endpoint *endpoint)
{
    return endpoint->config.paused != NULL && endpoint->config.paused(endpoint->config.context);
}

static bool is_readable(int descriptor)
{
    struct pollfd watched = {.fd = descriptor, .events = POLLIN};
    return poll(&watched, 1, 0) > 0;
}

static void serve_client(rc3ds_endpoint *endpoint)
{
    for (int reads = 0; reads < READS_PER_STEP && !is_paused(endpoint); reads++) {
        if (reads > 0 && !is_readable(endpoint->client))
            return;
        ssize_t received = recv(endpoint->client, endpoint->chunk, sizeof endpoint->chunk, 0);
        atomic_fetch_add(&endpoint->heard, 1);
        if (received <= 0 ||
            !rc3ds_server_feed(&endpoint->server, endpoint->chunk, (size_t)received)) {
            drop_client(endpoint);
            return;
        }
    }
}

static void answer_discovery(rc3ds_endpoint *endpoint)
{
    uint8_t query[RC3DS_FRAME_HEADER_SIZE + 1];
    struct sockaddr_in sender;
    socklen_t sender_length = sizeof sender;
    ssize_t received = recvfrom(endpoint->discovery, query, sizeof query, 0,
                                (struct sockaddr *)&sender, &sender_length);

    if (received <= 0)
        return;
    size_t length =
        rc3ds_discovery_answer(&endpoint->card, query, (size_t)received, endpoint->datagram);
    if (length == 0)
        return;
    atomic_fetch_add(&endpoint->heard, 1);
    sendto(endpoint->discovery, endpoint->datagram, length, 0, (struct sockaddr *)&sender,
           sender_length);
}

static bool announces(const rc3ds_endpoint *endpoint)
{
    return endpoint->discovery != NO_SOCKET && endpoint->config.now_ms != NULL;
}

static uint64_t now_ms(const rc3ds_endpoint *endpoint)
{
    return endpoint->config.now_ms(endpoint->config.context);
}

static void announce_when_due(rc3ds_endpoint *endpoint)
{
    struct sockaddr_in everyone = {
        .sin_family = AF_INET,
        .sin_port = htons(endpoint->card.port),
        .sin_addr.s_addr = htonl(INADDR_BROADCAST),
    };
    uint64_t now = now_ms(endpoint);

    if (now < endpoint->next_announce_ms)
        return;
    endpoint->next_announce_ms = now + RC3DS_ENDPOINT_ANNOUNCE_INTERVAL_MS;
    size_t length = rc3ds_discovery_announce(&endpoint->card, endpoint->datagram);
    if (length > 0)
        sendto(endpoint->discovery, endpoint->datagram, length, 0, (struct sockaddr *)&everyone,
               sizeof everyone);
}

static int wait_limit(const rc3ds_endpoint *endpoint, int timeout_ms)
{
    if (!announces(endpoint))
        return timeout_ms;
    uint64_t now = now_ms(endpoint);
    uint64_t until_announce =
        endpoint->next_announce_ms > now ? endpoint->next_announce_ms - now : 0;
    if (timeout_ms >= 0 && (uint64_t)timeout_ms < until_announce)
        return timeout_ms;
    return (int)until_announce;
}

bool rc3ds_endpoint_open(rc3ds_endpoint *endpoint, const rc3ds_endpoint_config *config)
{
    endpoint->config = *config;
    endpoint->listener = NO_SOCKET;
    endpoint->discovery = NO_SOCKET;
    endpoint->client = NO_SOCKET;
    endpoint->next_announce_ms = 0;
    atomic_init(&endpoint->heard, 0);
    if (config->security.find_key == NULL || config->security.random == NULL)
        return false;
    if (!open_sockets(endpoint))
        return false;
    endpoint->card = (rc3ds_discover_response){
        .role = config->identity.role,
        .build = config->identity.build,
        .title_id = config->identity.title_id,
        .port = bound_port(endpoint->listener),
        .name = config->name,
    };
    return true;
}

void rc3ds_endpoint_step(rc3ds_endpoint *endpoint, int timeout_ms)
{
    struct pollfd watched[WATCHED_SOCKETS];
    nfds_t count = 0;
    int client_slot = -1;
    int discovery_slot = -1;
    int listener_slot = -1;

    if (endpoint->client != NO_SOCKET && !is_paused(endpoint)) {
        client_slot = (int)count;
        watched[count++] = (struct pollfd){.fd = endpoint->client, .events = POLLIN};
    }
    if (endpoint->discovery != NO_SOCKET) {
        discovery_slot = (int)count;
        watched[count++] = (struct pollfd){.fd = endpoint->discovery, .events = POLLIN};
    }
    if (endpoint->client == NO_SOCKET && endpoint->listener != NO_SOCKET) {
        listener_slot = (int)count;
        watched[count++] = (struct pollfd){.fd = endpoint->listener, .events = POLLIN};
    }

    int ready = poll(watched, count, wait_limit(endpoint, timeout_ms));
    if (announces(endpoint))
        announce_when_due(endpoint);
    if (ready <= 0)
        return;
    if (discovery_slot >= 0 && watched[discovery_slot].revents != 0)
        answer_discovery(endpoint);
    if (client_slot >= 0 && watched[client_slot].revents != 0)
        serve_client(endpoint);
    else if (listener_slot >= 0 && watched[listener_slot].revents != 0)
        accept_client(endpoint);
}

uint16_t rc3ds_endpoint_port(const rc3ds_endpoint *endpoint)
{
    return endpoint->card.port;
}

bool rc3ds_endpoint_discoverable(const rc3ds_endpoint *endpoint)
{
    return endpoint->discovery != NO_SOCKET;
}

bool rc3ds_endpoint_connected(const rc3ds_endpoint *endpoint)
{
    return endpoint->client != NO_SOCKET;
}

uint32_t rc3ds_endpoint_heard(const rc3ds_endpoint *endpoint)
{
    return atomic_load(&endpoint->heard);
}

/* Ends the stream after what was sent, then reads until the host closes its side. */
static void wait_for_the_host_to_close(int client, int wait_ms)
{
    uint8_t ignored[64];
    struct pollfd watched = {.fd = client, .events = POLLIN};

    if (shutdown(client, SHUT_WR) < 0)
        return;
    for (int waited = 0; waited < wait_ms; waited += CLOSE_POLL_MS) {
        if (poll(&watched, 1, CLOSE_POLL_MS) > 0 && recv(client, ignored, sizeof ignored, 0) <= 0)
            return;
    }
}

void rc3ds_endpoint_close_after_replies(rc3ds_endpoint *endpoint, int wait_ms)
{
    if (endpoint->client != NO_SOCKET)
        wait_for_the_host_to_close(endpoint->client, wait_ms);
    rc3ds_endpoint_close(endpoint);
}

void rc3ds_endpoint_close(rc3ds_endpoint *endpoint)
{
    if (endpoint->client != NO_SOCKET)
        drop_client(endpoint);
    close_socket(&endpoint->listener);
    close_socket(&endpoint->discovery);
}
