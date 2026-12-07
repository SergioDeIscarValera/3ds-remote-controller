#include "ctr_directory.h"
#include "ctr_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/ctr_console.h"
#include "rc3ds/endpoint.h"
#include "stdio_file_system.h"

#include <3ds.h>

#include <arpa/inet.h>
#include <malloc.h>
#include <stdio.h>
#include <unistd.h>

#define SOC_BUFFER_SIZE 0x100000
#define CONSOLE_NAME_CAPACITY 32

#ifndef RC3DS_BUILD
#define RC3DS_BUILD 0
#endif

typedef struct {
    ctr_platform_state platform_state;
    rc3ds_platform platform;
    rc3ds_stdio_files sd;
    ctr_directory_state directory;
    rc3ds_file_system files;
    rc3ds_agent agent;
    rc3ds_endpoint endpoint;
} application;

static u8 console_name[CONSOLE_NAME_CAPACITY];

static uint64_t now_ms(void *context)
{
    (void)context;
    return osGetTime();
}

static void connection_closed(void *context)
{
    application *app = context;
    rc3ds_agent_connection_closed(&app->agent);
}

static bool launch_pending(void *context)
{
    const application *app = context;
    return app->platform_state.launch_pending;
}

static bool open_endpoint(application *app)
{
    rc3ds_endpoint_config config = {
        .bind_address = INADDR_ANY,
        .port = RC3DS_DEFAULT_PORT,
        .identity =
            {
                .role = RC3DS_ROLE_AGENT,
                .build = RC3DS_BUILD,
                .title_id = rc3ds_own_title_id(),
            },
        .routes = app->agent.routes,
        .route_count = RC3DS_AGENT_ROUTE_COUNT,
        .name = {console_name, (uint32_t)rc3ds_console_name(console_name, sizeof console_name)},
        .context = app,
        .now_ms = now_ms,
        .connection_closed = connection_closed,
        .paused = launch_pending,
    };
    return rc3ds_endpoint_open(&app->endpoint, &config);
}

static void print_banner(const application *app, bool listening)
{
    struct in_addr address = {.s_addr = (in_addr_t)gethostid()};
    printf("rc3ds agent, build %d\n", RC3DS_BUILD);
    if (!listening) {
        printf("could not listen on port %d\n", RC3DS_DEFAULT_PORT);
        return;
    }
    printf("%s:%d\n", inet_ntoa(address), rc3ds_endpoint_port(&app->endpoint));
    if (rc3ds_endpoint_discoverable(&app->endpoint))
        printf("discoverable as \"%.*s\"\n", (int)app->endpoint.card.name.length,
               app->endpoint.card.name.data);
    else
        printf("discovery is off\n");
    printf("START exits\n\n");
}

static void run(application *app, bool listening)
{
    bool connected = false;

    while (aptMainLoop() && !app->platform_state.launch_pending) {
        hidScanInput();
        if (hidKeysDown() & KEY_START)
            break;
        if (listening)
            rc3ds_endpoint_step(&app->endpoint, 0);
        if (rc3ds_endpoint_connected(&app->endpoint) != connected) {
            connected = !connected;
            printf(connected ? "client connected\n" : "client disconnected\n");
        }
        gspWaitForVBlank();
    }
}

int main(void)
{
    static application app;
    u32 *soc_buffer = memalign(0x1000, SOC_BUFFER_SIZE);

    gfxInitDefault();
    consoleInit(GFX_BOTTOM, NULL);
    aptSetSleepAllowed(false);
    if (R_FAILED(ctr_platform_start()))
        printf("some services are missing\n");
    socInit(soc_buffer, SOC_BUFFER_SIZE);

    app.platform = ctr_platform(&app.platform_state);
    app.sd = (rc3ds_stdio_files){.root = "sdmc:"};
    app.files = rc3ds_stdio_file_system(&app.sd);
    app.files.directories = ctr_directory_reader(&app.directory);
    rc3ds_agent_init(&app.agent, &app.platform, &app.files);
    bool listening = open_endpoint(&app);
    print_banner(&app, listening);

    run(&app, listening);

    if (listening)
        rc3ds_endpoint_close(&app.endpoint);
    socExit();
    ctr_platform_stop();
    gfxExit();
    return 0;
}
