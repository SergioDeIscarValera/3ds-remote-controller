/* The endpoint refuses to serve in clear: a title wired without session keys stays offline.
   It also lets a host read its last replies before the connection goes. */
#define _POSIX_C_SOURCE 200809L

#include "check.h"
#include "rc3ds/endpoint.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

enum { ACCEPT_WAIT_MS = 200, SHORT_WAIT_MS = 50, LONG_WAIT_MS = 5000 };

static bool no_key(void *context, const uint8_t id[RC3DS_PAIRING_ID_SIZE],
                   uint8_t key[RC3DS_PAIRING_KEY_SIZE])
{
    (void)context;
    (void)id;
    (void)key;
    return false;
}

static void zeros(void *context, uint8_t *out, size_t size)
{
    (void)context;
    memset(out, 0, size);
}

static rc3ds_endpoint_config loopback(rc3ds_security security)
{
    return (rc3ds_endpoint_config){
        .bind_address = INADDR_LOOPBACK,
        .identity = {.role = RC3DS_ROLE_AGENT},
        .security = security,
    };
}

static void an_endpoint_without_session_keys_does_not_open(void)
{
    static rc3ds_endpoint endpoint;
    rc3ds_endpoint_config without_keys = loopback((rc3ds_security){.random = zeros});
    rc3ds_endpoint_config without_randomness = loopback((rc3ds_security){.find_key = no_key});

    CHECK(!rc3ds_endpoint_open(&endpoint, &without_keys));
    CHECK(!rc3ds_endpoint_open(&endpoint, &without_randomness));
    rc3ds_endpoint_close(&endpoint);
}

static void an_endpoint_that_holds_sessions_opens_on_a_free_port(void)
{
    static rc3ds_endpoint endpoint;
    rc3ds_endpoint_config config = loopback((rc3ds_security){.find_key = no_key, .random = zeros});

    CHECK(rc3ds_endpoint_open(&endpoint, &config));
    CHECK(rc3ds_endpoint_port(&endpoint) != 0);
    rc3ds_endpoint_close(&endpoint);
}

static long elapsed_ms(const struct timespec *since)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (now.tv_sec - since->tv_sec) * 1000 + (now.tv_nsec - since->tv_nsec) / 1000000;
}

/* A host connected to an open endpoint, which has accepted it. */
static int connect_host(rc3ds_endpoint *endpoint, rc3ds_endpoint_config *config)
{
    CHECK(rc3ds_endpoint_open(endpoint, config));
    struct sockaddr_in address = {
        .sin_family = AF_INET,
        .sin_port = htons(rc3ds_endpoint_port(endpoint)),
        .sin_addr.s_addr = htonl(INADDR_LOOPBACK),
    };
    int host = socket(AF_INET, SOCK_STREAM, 0);
    CHECK(connect(host, (struct sockaddr *)&address, sizeof address) == 0);
    rc3ds_endpoint_step(endpoint, ACCEPT_WAIT_MS);
    CHECK(rc3ds_endpoint_connected(endpoint));
    return host;
}

static void a_close_after_replies_ends_once_the_host_has_closed(void)
{
    static rc3ds_endpoint endpoint;
    rc3ds_endpoint_config config = loopback((rc3ds_security){.find_key = no_key, .random = zeros});
    int host = connect_host(&endpoint, &config);
    struct timespec started;

    close(host);
    clock_gettime(CLOCK_MONOTONIC, &started);
    rc3ds_endpoint_close_after_replies(&endpoint, LONG_WAIT_MS);

    CHECK(elapsed_ms(&started) < LONG_WAIT_MS / 2);
    CHECK(!rc3ds_endpoint_connected(&endpoint));
}

static void a_close_after_replies_ends_the_stream_then_gives_up_on_a_silent_host(void)
{
    static rc3ds_endpoint endpoint;
    rc3ds_endpoint_config config = loopback((rc3ds_security){.find_key = no_key, .random = zeros});
    int host = connect_host(&endpoint, &config);
    struct timespec started;
    uint8_t byte;

    clock_gettime(CLOCK_MONOTONIC, &started);
    rc3ds_endpoint_close_after_replies(&endpoint, SHORT_WAIT_MS);

    long waited = elapsed_ms(&started);
    CHECK(waited >= SHORT_WAIT_MS - 10 && waited < LONG_WAIT_MS / 2);
    CHECK(recv(host, &byte, 1, 0) <= 0);
    close(host);
}

static void what_hosts_send_is_counted(void)
{
    static rc3ds_endpoint endpoint;
    rc3ds_endpoint_config config = loopback((rc3ds_security){.find_key = no_key, .random = zeros});
    int host = connect_host(&endpoint, &config);
    uint32_t heard = rc3ds_endpoint_heard(&endpoint);

    CHECK(heard > 0);
    rc3ds_endpoint_step(&endpoint, 0);
    CHECK(rc3ds_endpoint_heard(&endpoint) == heard);
    CHECK(send(host, "R", 1, 0) == 1);
    rc3ds_endpoint_step(&endpoint, ACCEPT_WAIT_MS);
    CHECK(rc3ds_endpoint_heard(&endpoint) == heard + 1);
    close(host);
    rc3ds_endpoint_close(&endpoint);
}

int main(void)
{
    RUN(an_endpoint_without_session_keys_does_not_open);
    RUN(an_endpoint_that_holds_sessions_opens_on_a_free_port);
    RUN(a_close_after_replies_ends_once_the_host_has_closed);
    RUN(a_close_after_replies_ends_the_stream_then_gives_up_on_a_silent_host);
    RUN(what_hosts_send_is_counted);
    return check_failures == 0 ? 0 : 1;
}
