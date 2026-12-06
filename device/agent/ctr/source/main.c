#include "ctr_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/messages.h"

#include <3ds.h>

#include <arpa/inet.h>
#include <malloc.h>
#include <poll.h>
#include <stdio.h>
#include <sys/socket.h>
#include <unistd.h>

#define SOC_BUFFER_SIZE 0x100000
#define READ_CHUNK_SIZE 0x4000
#define READS_PER_FRAME 8
#define NO_SOCKET (-1)

#ifndef RC3DS_BUILD
#define RC3DS_BUILD 0
#endif

typedef struct {
    ctr_platform_state platform_state;
    rc3ds_platform platform;
    rc3ds_agent agent;
    rc3ds_server server;
    int listener;
    int client;
} application;

static u8 incoming[RC3DS_SERVER_INCOMING_SIZE];
static u8 outgoing[RC3DS_SERVER_OUTGOING_SIZE];
static u8 read_chunk[READ_CHUNK_SIZE];

static bool write_all(void *context, const uint8_t *data, size_t size)
{
    int client = *(int *)context;
    while (size > 0) {
        ssize_t sent = send(client, data, size, 0);
        if (sent <= 0)
            return false;
        data += sent;
        size -= (size_t)sent;
    }
    return true;
}

static bool is_readable(int descriptor)
{
    struct pollfd watched = {.fd = descriptor, .events = POLLIN};
    return poll(&watched, 1, 0) > 0;
}

static int open_listener(void)
{
    struct sockaddr_in address = {
        .sin_family = AF_INET,
        .sin_port = htons(RC3DS_DEFAULT_PORT),
        .sin_addr.s_addr = htonl(INADDR_ANY),
    };
    int listener = socket(AF_INET, SOCK_STREAM, 0);

    if (listener < 0)
        return NO_SOCKET;
    if (bind(listener, (struct sockaddr *)&address, sizeof address) < 0 ||
        listen(listener, 1) < 0) {
        close(listener);
        return NO_SOCKET;
    }
    return listener;
}

static void accept_client(application *app)
{
    app->client = accept(app->listener, NULL, NULL);
    if (app->client < 0) {
        app->client = NO_SOCKET;
        return;
    }

    rc3ds_server_config config = {
        .identity =
            {
                .role = RC3DS_ROLE_AGENT,
                .build = RC3DS_BUILD,
                .title_id = ctr_own_title_id(),
            },
        .routes = app->agent.routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .write = write_all,
        .write_context = &app->client,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&app->server, &config);
    printf("client connected\n");
}

static void drop_client(application *app)
{
    rc3ds_agent_connection_closed(&app->agent);
    close(app->client);
    app->client = NO_SOCKET;
    printf("client disconnected\n");
}

static void serve_client(application *app)
{
    for (int reads = 0; reads < READS_PER_FRAME && is_readable(app->client); reads++) {
        ssize_t received = recv(app->client, read_chunk, sizeof read_chunk, 0);
        if (received <= 0 || !rc3ds_server_feed(&app->server, read_chunk, (size_t)received)) {
            drop_client(app);
            return;
        }
        if (app->platform_state.launch_pending)
            return;
    }
}

static void print_banner(const application *app)
{
    struct in_addr address = {.s_addr = (in_addr_t)gethostid()};
    printf("rc3ds agent, build %d\n", RC3DS_BUILD);
    if (app->listener == NO_SOCKET)
        printf("could not listen on port %d\n", RC3DS_DEFAULT_PORT);
    else
        printf("%s:%d\n", inet_ntoa(address), RC3DS_DEFAULT_PORT);
    printf("START exits\n\n");
}

static void run(application *app)
{
    while (aptMainLoop() && !app->platform_state.launch_pending) {
        hidScanInput();
        if (hidKeysDown() & KEY_START)
            break;

        if (app->client == NO_SOCKET && app->listener != NO_SOCKET && is_readable(app->listener))
            accept_client(app);
        else if (app->client != NO_SOCKET)
            serve_client(app);
        gspWaitForVBlank();
    }
}

int main(void)
{
    static application app = {.listener = NO_SOCKET, .client = NO_SOCKET};
    u32 *soc_buffer = memalign(0x1000, SOC_BUFFER_SIZE);

    gfxInitDefault();
    consoleInit(GFX_BOTTOM, NULL);
    aptSetSleepAllowed(false);
    if (R_FAILED(ctr_platform_start()))
        printf("some services are missing\n");
    socInit(soc_buffer, SOC_BUFFER_SIZE);

    app.platform = ctr_platform(&app.platform_state);
    rc3ds_agent_init(&app.agent, &app.platform);
    app.listener = open_listener();
    print_banner(&app);

    run(&app);

    if (app.client != NO_SOCKET)
        drop_client(&app);
    if (app.listener != NO_SOCKET)
        close(app.listener);
    socExit();
    ctr_platform_stop();
    gfxExit();
    return 0;
}
