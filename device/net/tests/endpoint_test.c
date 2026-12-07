/* The endpoint refuses to serve in clear: a title wired without session keys stays offline. */
#include "check.h"
#include "rc3ds/endpoint.h"

#include <netinet/in.h>
#include <string.h>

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

int main(void)
{
    RUN(an_endpoint_without_session_keys_does_not_open);
    RUN(an_endpoint_that_holds_sessions_opens_on_a_free_port);
    return check_failures == 0 ? 0 : 1;
}
