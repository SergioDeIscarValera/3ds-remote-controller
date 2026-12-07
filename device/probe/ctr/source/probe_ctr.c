/* The probe inside a game. The game links it through probe.mk, which wraps these
   libctru functions so the game's source does not change:

   aptMainLoop  the first call starts the probe; it returns false once the host asks
                the game to stop, so the game leaves its loop and runs its own cleanup.
   socInit      the probe and the game share one soc:u session, which libctru cannot
   socExit      open twice and closes without counting its users. */

#include "rc3ds/ctr_console.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/launch.h"
#include "rc3ds/probe.h"

#include <3ds.h>

#include <malloc.h>
#include <netinet/in.h>
#include <stdatomic.h>
#include <stdlib.h>

#ifndef RC3DS_BUILD
#define RC3DS_BUILD 0
#endif

#define SOC_BUFFER_SIZE 0x80000
#define SOC_BUFFER_ALIGNMENT 0x1000
#define THREAD_STACK_SIZE 0x8000
#define STEP_TIMEOUT_MS 50
#define DELIVER_ARGUMENT_SIZE 0x300
#define DELIVER_HMAC_SIZE 0x20
#define JOIN_TIMEOUT_NS 1000000000ULL
#define NAME_CAPACITY 32
#define HIGHEST_APPLICATION_PRIORITY 0x18
#define DEFAULT_MAIN_PRIORITY 0x30
#define DEFAULT_CORE (-2)

bool __real_aptMainLoop(void);
Result __real_socInit(u32 *context_addr, u32 context_size);
Result __real_socExit(void);

static struct {
    bool started;
    bool running;
    bool sockets_up;
    atomic_bool quitting;
    Thread thread;
    rc3ds_probe probe;
    rc3ds_endpoint endpoint;
    u8 name[NAME_CAPACITY];
} probe;

static void return_to_the_agent_on_exit(void)
{
    static u8 argument[DELIVER_ARGUMENT_SIZE];
    u8 hmac[DELIVER_HMAC_SIZE];
    u64 sender = 0;
    bool received = false;
    uint64_t agent = 0;

    if (R_SUCCEEDED(APT_ReceiveDeliverArg(argument, sizeof argument, hmac, &sender, &received)) &&
        received && rc3ds_launch_argument_read(argument, sizeof argument, &agent))
        aptSetChainloader(agent, MEDIATYPE_SD);
}

static bool start_sockets(void)
{
    if (probe.sockets_up)
        return true;
    u32 *buffer = memalign(SOC_BUFFER_ALIGNMENT, SOC_BUFFER_SIZE);
    if (buffer == NULL)
        return false;
    if (R_FAILED(__real_socInit(buffer, SOC_BUFFER_SIZE))) {
        free(buffer);
        return false;
    }
    probe.sockets_up = true;
    return true;
}

static uint64_t now_ms(void *context)
{
    (void)context;
    return osGetTime();
}

static size_t read_console_name(void)
{
    size_t length = 0;
    if (R_SUCCEEDED(cfguInit())) {
        length = rc3ds_console_name(probe.name, sizeof probe.name);
        cfguExit();
    }
    return length;
}

static bool open_endpoint(void)
{
    rc3ds_endpoint_config config = {
        .bind_address = INADDR_ANY,
        .port = RC3DS_DEFAULT_PORT,
        .identity =
            {
                .role = RC3DS_ROLE_PROBE,
                .build = RC3DS_BUILD,
                .title_id = rc3ds_own_title_id(),
            },
        .routes = probe.probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .name = {probe.name, (uint32_t)read_console_name()},
        .now_ms = now_ms,
    };
    return rc3ds_endpoint_open(&probe.endpoint, &config);
}

static void serve(void *argument)
{
    (void)argument;
    while (!atomic_load(&probe.quitting))
        rc3ds_endpoint_step(&probe.endpoint, STEP_TIMEOUT_MS);
}

static int serving_priority(void)
{
    s32 main_priority = DEFAULT_MAIN_PRIORITY;
    svcGetThreadPriority(&main_priority, CUR_THREAD_HANDLE);
    return main_priority > HIGHEST_APPLICATION_PRIORITY ? (int)main_priority - 1
                                                        : HIGHEST_APPLICATION_PRIORITY;
}

static void stop_sockets(void)
{
    if (!probe.sockets_up)
        return;
    __real_socExit();
    probe.sockets_up = false;
}

/* Runs before libctru's own exit, so the port is free again when the agent starts. */
static void shut_down(void)
{
    atomic_store(&probe.quitting, true);
    threadJoin(probe.thread, JOIN_TIMEOUT_NS);
    threadFree(probe.thread);
    rc3ds_endpoint_close(&probe.endpoint);
    probe.running = false;
    stop_sockets();
}

static void start(void)
{
    probe.started = true;
    return_to_the_agent_on_exit();
    rc3ds_probe_init(&probe.probe);
    atomic_init(&probe.quitting, false);
    if (!start_sockets())
        return;
    if (!open_endpoint()) {
        stop_sockets();
        return;
    }
    probe.thread =
        threadCreate(serve, NULL, THREAD_STACK_SIZE, serving_priority(), DEFAULT_CORE, false);
    if (probe.thread == NULL) {
        rc3ds_endpoint_close(&probe.endpoint);
        stop_sockets();
        return;
    }
    probe.running = true;
    atexit(shut_down);
}

bool __wrap_aptMainLoop(void)
{
    if (!probe.started)
        start();
    bool keep_running = __real_aptMainLoop();
    return keep_running && !(probe.running && rc3ds_probe_stop_requested(&probe.probe));
}

Result __wrap_socInit(u32 *context_addr, u32 context_size)
{
    if (probe.sockets_up)
        return 0;
    Result result = __real_socInit(context_addr, context_size);
    if (R_SUCCEEDED(result))
        probe.sockets_up = true;
    return result;
}

Result __wrap_socExit(void)
{
    if (probe.running)
        return 0;
    stop_sockets();
    return 0;
}
