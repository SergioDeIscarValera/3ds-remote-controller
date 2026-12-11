#define _POSIX_C_SOURCE 200809L

#include "arguments.h"
#include "posix_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/endpoint.h"
#include "stdio_file_system.h"

#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

enum { SIMULATOR_BUILD = 0, SD_MODE = 0755, STEP_MS = 50 };

#define NAME "simulator"

static const uint64_t AGENT_TITLE_ID = 0x000400000F3D5A00;

static void connection_closed(void *context)
{
    rc3ds_agent_connection_closed(context);
}

/* RC3DS_SIMULATOR_PAIRING says what the person at the simulated console does when asked to
   pair: accept, the default, decline, or wait, which lets the minute run out. */
static void answer_pairing(rc3ds_pairing_service *pairing, const char *answer)
{
    const char *host;
    uint32_t code;
    if (!rc3ds_pairing_question(pairing, &host, &code))
        return;
    if (strcmp(answer, "wait") != 0) {
        bool accepted = strcmp(answer, "decline") != 0;
        printf("pairing with \"%s\", code %06u: %s\n", host, (unsigned)code,
               accepted ? "accepted" : "declined");
        fflush(stdout);
        rc3ds_pairing_answer(pairing, accepted);
    }
    rc3ds_pairing_tick(pairing);
}

/* The console drops the connection and starts the agent again; the simulator opens its port
   anew, on the same number, and records it. */
static bool restart(rc3ds_endpoint *endpoint, rc3ds_endpoint_config *config,
                    posix_platform_state *state)
{
    state->launched = 0;
    config->port = rc3ds_endpoint_port(endpoint);
    rc3ds_endpoint_close_after_replies(endpoint, RC3DS_ENDPOINT_CLOSE_WAIT_MS);
    if (!rc3ds_endpoint_open(endpoint, config)) {
        perror("listen");
        return false;
    }
    return true;
}

int main(int argc, char **argv)
{
    static rc3ds_agent agent;
    static rc3ds_endpoint endpoint;
    uint16_t port;
    const char *directory;
    if (!simulator_arguments(argc, argv, &port, &directory))
        return 2;

    posix_platform_state state = {.directory = directory};
    rc3ds_platform platform = posix_platform(&state);
    static char sd_root[RC3DS_STDIO_ROOT_MAX_LENGTH];
    snprintf(sd_root, sizeof sd_root, "%s/sd", state.directory);
    mkdir(sd_root, SD_MODE);
    static rc3ds_stdio_files sd = {.root = sd_root};
    rc3ds_file_system files = rc3ds_stdio_file_system(&sd);
    rc3ds_agent_init(&agent, &platform, &files, AGENT_TITLE_ID);
    static agent_screens screens;
    screens.agent = &agent;
    state.screens = &screens;

    rc3ds_endpoint_config config = {
        .bind_address = INADDR_LOOPBACK,
        .port = port,
        .identity =
            {
                .role = RC3DS_ROLE_AGENT,
                .build = SIMULATOR_BUILD,
                .title_id = AGENT_TITLE_ID,
                .console_id = rc3ds_pairing_console_id(&agent.pairing),
            },
        .security = rc3ds_pairing_security(&agent.pairing),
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
    screens.identity = (rc3ds_home_identity){
        .address = "127.0.0.1",
        .port = rc3ds_endpoint_port(&endpoint),
        .build = SIMULATOR_BUILD,
        .discoverable = true,
        .name = NAME,
    };
    rc3ds_screen_log_add(&screens.log, RC3DS_LOG_NOTE, "simulated agent started");
    printf("listening on 127.0.0.1:%u\n", rc3ds_endpoint_port(&endpoint));
    fflush(stdout);

    const char *pairing_answer = getenv("RC3DS_SIMULATOR_PAIRING");
    for (;;) {
        rc3ds_endpoint_step(&endpoint, STEP_MS);
        answer_pairing(&agent.pairing, pairing_answer != NULL ? pairing_answer : "accept");
        if (state.launched == AGENT_TITLE_ID && !restart(&endpoint, &config, &state))
            return 1;
    }
}
