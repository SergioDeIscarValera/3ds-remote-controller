#include "ctr_directory.h"
#include "ctr_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/ctr_console.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/home_screen.h"
#include "stdio_file_system.h"

#include <3ds.h>

#include <arpa/inet.h>
#include <malloc.h>
#include <stdio.h>
#include <unistd.h>

#define SOC_BUFFER_SIZE 0x100000
#define CONSOLE_NAME_CAPACITY 32
#define FORGET_KEYS (KEY_L | KEY_R | KEY_START)
#define FORGET_HOLD_MS 2000
#define FRAME_MS 16
#define TOP_WIDTH 400
#define TOP_HEIGHT 240

#ifndef RC3DS_BUILD
#define RC3DS_BUILD 0
#endif

typedef struct {
    bool asking;
    u64 forget_held_since;
    bool forgot;
} pairing_screen;

typedef struct {
    ctr_platform_state platform_state;
    rc3ds_platform platform;
    rc3ds_stdio_files sd;
    ctr_directory_state directory;
    rc3ds_file_system files;
    rc3ds_agent agent;
    rc3ds_endpoint endpoint;
    pairing_screen pairing;
    rc3ds_home_identity identity;
    rc3ds_home_screen home;
    rc3ds_canvas top;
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
                .console_id = rc3ds_pairing_console_id(&app->agent.pairing),
            },
        .security = rc3ds_pairing_security(&app->agent.pairing),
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
    printf("START exits\n");
    printf("Hold L and R, then START, for 2 s\nto forget every paired host\n\n");
}

static void describe_identity(application *app, bool listening)
{
    struct in_addr address = {.s_addr = (in_addr_t)gethostid()};
    rc3ds_home_identity *identity = &app->identity;
    snprintf(identity->address, sizeof identity->address, "%s", inet_ntoa(address));
    identity->port = listening ? rc3ds_endpoint_port(&app->endpoint) : RC3DS_DEFAULT_PORT;
    identity->build = RC3DS_BUILD;
    identity->discoverable = listening && rc3ds_endpoint_discoverable(&app->endpoint);
    if (identity->discoverable)
        snprintf(identity->name, sizeof identity->name, "%.*s", (int)app->endpoint.card.name.length,
                 (const char *)app->endpoint.card.name.data);
}

/* Draws the top screen only when what it shows changed, so an idle agent spends nothing
   on it. */
static void show_state(application *app, bool listening, bool connected)
{
    const ctr_platform_state *platform = &app->platform_state;
    rc3ds_home_state state =
        rc3ds_home_state_of(&app->agent, listening, connected,
                            platform->launch_pending ? platform->launch_title_id : 0);
    if (!rc3ds_home_screen_update(&app->home, &app->top, &state, &app->identity))
        return;
    gfxFlushBuffers();
    gfxScreenSwapBuffers(GFX_TOP, false);
}

static void attend_pairing(application *app, u32 down)
{
    rc3ds_pairing_service *pairing = &app->agent.pairing;
    const char *host;
    uint32_t code;
    bool asking = rc3ds_pairing_question(pairing, &host, &code);

    if (asking && !app->pairing.asking)
        printf("\nPair with \"%s\"?\nCode  %03lu %03lu\nA if the host shows the same code,\n"
               "B if not\n",
               host, (unsigned long)(code / 1000), (unsigned long)(code % 1000));
    if (asking && (down & (KEY_A | KEY_B))) {
        bool accepted = (down & KEY_A) != 0;
        rc3ds_pairing_answer(pairing, accepted);
        printf(accepted ? "paired\n\n" : "declined\n\n");
        asking = false;
    } else if (!asking && app->pairing.asking) {
        printf("pairing ended without an answer\n\n");
    }
    app->pairing.asking = asking;
    rc3ds_pairing_tick(pairing);
}

static void forget_on_hold(application *app, u32 held)
{
    pairing_screen *screen = &app->pairing;
    if ((held & FORGET_KEYS) != FORGET_KEYS) {
        screen->forget_held_since = 0;
        screen->forgot = false;
        return;
    }
    if (screen->forget_held_since == 0)
        screen->forget_held_since = osGetTime();
    if (screen->forgot || osGetTime() - screen->forget_held_since < FORGET_HOLD_MS)
        return;
    screen->forgot = true;
    rc3ds_platform_result result = rc3ds_pairing_forget_all(&app->agent.pairing);
    if (result == RC3DS_PLATFORM_OK)
        printf("forgot every host\n\n");
    else
        printf("no host to forget (%08lx)\n\n", (unsigned long)result);
}

/* Waits on the network until the frame ends, so requests are served as they arrive
   instead of once a frame. */
static void serve_until(application *app, u64 frame_end)
{
    for (u64 now = osGetTime(); now < frame_end; now = osGetTime())
        rc3ds_endpoint_step(&app->endpoint, (int)(frame_end - now));
}

static void run(application *app, bool listening)
{
    bool connected = false;

    while (aptMainLoop() && !app->platform_state.launch_pending) {
        u64 frame_end = osGetTime() + FRAME_MS;
        hidScanInput();
        u32 down = hidKeysDown();
        u32 held = hidKeysHeld();
        if ((down & KEY_START) && (held & (KEY_L | KEY_R)) == 0)
            break;
        forget_on_hold(app, held);
        if (rc3ds_endpoint_connected(&app->endpoint) != connected) {
            connected = !connected;
            printf(connected ? "client connected\n" : "client disconnected\n");
        }
        attend_pairing(app, down);
        show_state(app, listening, connected);
        if (listening)
            serve_until(app, frame_end);
        else
            gspWaitForVBlank();
    }
    show_state(app, listening, connected);
}

int main(void)
{
    static application app;
    u32 *soc_buffer = memalign(0x1000, SOC_BUFFER_SIZE);

    gfxInitDefault();
    gfxSetDoubleBuffering(GFX_TOP, false);
    app.top =
        (rc3ds_canvas){gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL), TOP_WIDTH, TOP_HEIGHT};
    consoleInit(GFX_BOTTOM, NULL);
    aptSetSleepAllowed(false);
    if (R_FAILED(ctr_platform_start()))
        printf("some services are missing\n");
    socInit(soc_buffer, SOC_BUFFER_SIZE);

    app.platform = ctr_platform(&app.platform_state);
    app.sd = (rc3ds_stdio_files){.root = "sdmc:"};
    app.files = rc3ds_stdio_file_system(&app.sd);
    app.files.directories = ctr_directory_reader(&app.directory);
    rc3ds_agent_init(&app.agent, &app.platform, &app.files, rc3ds_own_title_id());
    bool listening = open_endpoint(&app);
    print_banner(&app, listening);
    describe_identity(&app, listening);

    run(&app, listening);

    if (listening)
        rc3ds_endpoint_close(&app.endpoint);
    socExit();
    ctr_platform_stop();
    gfxExit();
    return 0;
}
