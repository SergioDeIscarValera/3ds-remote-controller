#include "ctr_directory.h"
#include "ctr_platform.h"
#include "rc3ds/agent.h"
#include "rc3ds/ctr_console.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/home_screen.h"
#include "rc3ds/launch.h"
#include "rc3ds/screen_log.h"
#include "stdio_file_system.h"

#include <3ds.h>

#include <arpa/inet.h>
#include <malloc.h>
#include <stdarg.h>
#include <stdio.h>
#include <unistd.h>

#define SOC_BUFFER_SIZE 0x100000
#define CONSOLE_NAME_CAPACITY 32
#define FORGET_KEYS (KEY_L | KEY_R | KEY_START)
#define FORGET_HOLD_MS 2000
#define FRAME_MS 16
#define TOP_WIDTH 400
#define BOTTOM_WIDTH 320
#define SCREEN_HEIGHT 240
#define SECONDS_A_DAY 86400
#define PIXEL_SIZE 3
#define DELIVER_ARGUMENT_SIZE 0x300
#define DELIVER_HMAC_SIZE 0x20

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
    bool updated;
    rc3ds_canvas top;
    rc3ds_screen_log log;
    rc3ds_canvas bottom;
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

/* Adds a line to the bottom screen, after the time of day. */
static void note(application *app, rc3ds_log_tone tone, const char *format, ...)
    __attribute__((format(printf, 3, 4)));

static void note(application *app, rc3ds_log_tone tone, const char *format, ...)
{
    char text[RC3DS_LOG_LINE_CAPACITY];
    va_list arguments;
    va_start(arguments, format);
    vsnprintf(text, sizeof text, format, arguments);
    va_end(arguments);
    unsigned seconds = (unsigned)(osGetTime() / 1000 % SECONDS_A_DAY);
    rc3ds_screen_log_add(&app->log, tone, "%02u:%02u:%02u  %s", seconds / 3600, seconds / 60 % 60,
                         seconds % 60, text);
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

/* Flushes the screen's pixels from the cache, and no other screen's, then shows them. */
static void present(const rc3ds_canvas *canvas, gfxScreen_t screen)
{
    GSPGPU_FlushDataCache(canvas->pixels, (u32)canvas->width * canvas->height * PIXEL_SIZE);
    gfxScreenSwapBuffers(screen, false);
}

static void note_status(application *app, const rc3ds_home_state *state)
{
    switch (state->status) {
    case RC3DS_HOME_INSTALLING:
        note(app, RC3DS_LOG_NOTE, "installing %016llX", (unsigned long long)state->title_id);
        break;
    case RC3DS_HOME_LAUNCHING:
        note(app, RC3DS_LOG_NOTE, "launching %016llX", (unsigned long long)state->title_id);
        break;
    case RC3DS_HOME_UPDATING:
        note(app, RC3DS_LOG_GOOD, "installed a new agent; updating");
        break;
    default:
        break;
    }
}

/* Whether the build before this one installed this one and launched it: it then hands
   over its own title id as the title to return to. */
static bool launched_by_an_update(uint64_t own_title_id)
{
    static u8 argument[DELIVER_ARGUMENT_SIZE];
    u8 hmac[DELIVER_HMAC_SIZE];
    u64 sender = 0;
    bool received = false;
    uint64_t returner = 0;
    uint8_t flags = 0;

    return R_SUCCEEDED(
               APT_ReceiveDeliverArg(argument, sizeof argument, hmac, &sender, &received)) &&
           received && rc3ds_launch_argument_read(argument, sizeof argument, &returner, &flags) &&
           returner == own_title_id && (flags & RC3DS_LAUNCH_UPDATED) != 0;
}

/* Draws each screen only when what it shows changed, so an idle agent spends nothing on
   them. */
static void show_state(application *app, bool listening, bool connected)
{
    const ctr_platform_state *platform = &app->platform_state;
    rc3ds_home_state state = rc3ds_home_state_of(
        &app->agent, listening, connected, platform->launch_pending ? platform->launch_title_id : 0,
        &app->updated);
    if (app->home.drawn && app->home.shown.status != state.status)
        note_status(app, &state);
    bool top = rc3ds_home_screen_update(&app->home, &app->top, &state, &app->identity);
    bool bottom = rc3ds_screen_log_draw(&app->log, &app->bottom);
    if (top)
        present(&app->top, GFX_TOP);
    if (bottom)
        present(&app->bottom, GFX_BOTTOM);
}

static void attend_pairing(application *app, u32 down)
{
    rc3ds_pairing_service *pairing = &app->agent.pairing;
    const char *host;
    uint32_t code;
    bool asking = rc3ds_pairing_question(pairing, &host, &code);

    if (asking && !app->pairing.asking)
        note(app, RC3DS_LOG_NOTE, "pair with \"%s\"?", host);
    if (asking && (down & (KEY_A | KEY_B))) {
        bool accepted = (down & KEY_A) != 0;
        if (accepted)
            note(app, RC3DS_LOG_GOOD, "paired with \"%s\"", host);
        else
            note(app, RC3DS_LOG_NOTE, "declined \"%s\"", host);
        rc3ds_pairing_answer(pairing, accepted);
        asking = false;
    } else if (!asking && app->pairing.asking) {
        note(app, RC3DS_LOG_NOTE, "pairing ended without an answer");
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
        note(app, RC3DS_LOG_GOOD, "forgot every host");
    else
        note(app, RC3DS_LOG_BAD, "no host to forget (%08lx)", (unsigned long)result);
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
            note(app, RC3DS_LOG_NOTE, connected ? "host connected" : "host disconnected");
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
    gfxSetScreenFormat(GFX_BOTTOM, GSP_BGR8_OES);
    gfxSetDoubleBuffering(GFX_TOP, false);
    gfxSetDoubleBuffering(GFX_BOTTOM, false);
    app.top =
        (rc3ds_canvas){gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL), TOP_WIDTH, SCREEN_HEIGHT};
    app.bottom = (rc3ds_canvas){gfxGetFramebuffer(GFX_BOTTOM, GFX_LEFT, NULL, NULL), BOTTOM_WIDTH,
                                SCREEN_HEIGHT};
    aptSetSleepAllowed(false);
    app.updated = launched_by_an_update(rc3ds_own_title_id());
    if (app.updated)
        note(&app, RC3DS_LOG_GOOD, "updated to build %d", RC3DS_BUILD);
    else
        note(&app, RC3DS_LOG_NOTE, "agent build %d started", RC3DS_BUILD);
    if (R_FAILED(ctr_platform_start()))
        note(&app, RC3DS_LOG_BAD, "some services are missing");
    socInit(soc_buffer, SOC_BUFFER_SIZE);

    app.platform = ctr_platform(&app.platform_state);
    app.sd = (rc3ds_stdio_files){.root = "sdmc:"};
    app.files = rc3ds_stdio_file_system(&app.sd);
    app.files.directories = ctr_directory_reader(&app.directory);
    rc3ds_agent_init(&app.agent, &app.platform, &app.files, rc3ds_own_title_id());
    bool listening = open_endpoint(&app);
    if (!listening)
        note(&app, RC3DS_LOG_BAD, "could not listen on port %d", RC3DS_DEFAULT_PORT);
    describe_identity(&app, listening);

    run(&app, listening);

    if (listening)
        rc3ds_endpoint_close_after_replies(&app.endpoint, RC3DS_ENDPOINT_CLOSE_WAIT_MS);
    socExit();
    ctr_platform_stop();
    gfxExit();
    return 0;
}
