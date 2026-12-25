/* The probe inside a game. The game links it through probe.mk, which wraps these
   libctru functions so the game's source does not change:

   aptMainLoop  the first call starts the probe; it returns false once the host asks
                the game to stop, so the game leaves its loop and runs its own cleanup.
                frame_start_ctr.c wraps it and calls ctr_main_loop here.
   socInit      the probe and the game share one soc:u session, which libctru cannot
   socExit      open twice and closes without counting its users. Its buffer is the
                probe's, since a game that runs again has freed its own.
   __libctru_exit  a title the system launched ends with its memory still mapped.
                libctru unmaps the heap first, for a homebrew loader to reuse; a
                thread still running then writes to a stack that is gone, and the
                kernel can die handling that fault. A game that crashed leaves
                GSP's event thread running, since it never calls gfxExit. What
                aptExit leaves in __system_retAddr still runs: it tells the system that
                the title has closed.
   consoleInit  replaces stdout and stderr, so the probe captures them again.
   hidScanInput and the hid getters, in input_ctr.c, add the input the host plays
   to the real one. A game that reads the C-stick or HID shared memory directly
   sees only the real input there.

   main and exit, in restart_ctr.c, let the host run the game's main again. gspInit and
   svcCreateEvent, in gpu_ctr.c, keep each run from taking a kernel object for good, and
   with svcMapMemoryBlock, C3D_Init and aptHook tell it what it needs to bring back a GPU
   that hangs.

   __assert_func and abort, in crash_ctr.c, record the failure for the host before
   the game leaves, as CPU exceptions are.

   gspWaitForEvent, gspWaitForAnyEvent and gxCmdQueueWait, in metrics_ctr.c, time
   the main thread's waits, so each frame's CPU time leaves them out. The last one also
   finds out when the GPU hangs.

   svcGetSystemTick, in clock_ctr.c, threadCreate, in threads_ctr.c, linearAlloc,
   and linearMemAlign, in recording_ctr.c, and ndspInit and the calls that queue its
   buffers, in sound_ctr.c, tell the recorder what it needs to take the game back in
   time. The calls that give out file descriptors, poll and _close_r, in
   sockets_ctr.c, keep the probe's sockets out of the game's memory for it.
   C3D_FrameBegin and C3D_FrameSync wait for the display, but in the frames that a
   replay hurries through.

   Each call to aptMainLoop also copies the values the game watches through
   rc3ds_game.h, and runs what waits for a moment when no frame is being drawn:
   handing over the frame on screen, or changing the game's code. When the host
   pauses or steps the game, aptMainLoop holds there: it still runs that work and
   libctru's own aptMainLoop, so the HOME Menu and closing the game still work.

   stdout and stderr are captured from before main, so output written before a
   console exists, or by a game that never opens one, is kept too. */

#include "burst_ctr.h"
#include "clock_ctr.h"
#include "crash_ctr.h"
#include "frame_job_ctr.h"
#include "frame_start_ctr.h"
#include "input_ctr.h"
#include "live_ctr.h"
#include "metrics_ctr.h"
#include "rc3ds/ctr_console.h"
#include "rc3ds/ctr_files.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/game_state.h"
#include "rc3ds/keys.h"
#include "rc3ds/launch.h"
#include "rc3ds/probe.h"
#include "recording_ctr.h"
#include "restart_ctr.h"
#include "room_ctr.h"
#include "screens_ctr.h"
#include "sockets_ctr.h"
#include "spare_ctr.h"
#include "stops_ctr.h"
#include "trace_ctr.h"

#include <3ds.h>

#include <netinet/in.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/iosupport.h>

#ifndef RC3DS_BUILD
#define RC3DS_BUILD 0
#endif

#define SOC_BUFFER_SIZE 0x20000
#define THREAD_STACK_SIZE 0x8000
#define STEP_TIMEOUT_MS 50
#define SPARE_TIMEOUT_MS 8
#define DELIVER_ARGUMENT_SIZE 0x300
#define DELIVER_HMAC_SIZE 0x20
#define JOIN_TIMEOUT_NS 1000000000ULL
#define NAME_CAPACITY 32
#define HIGHEST_APPLICATION_PRIORITY 0x18
#define DEFAULT_MAIN_PRIORITY 0x30
#define DEFAULT_CORE (-2)
#define HOLD_POLL_NS 1000000LL

bool __real_aptMainLoop(void);
Result __real_socInit(u32 *context_addr, u32 context_size);
Result __real_socExit(void);
void __real___libctru_exit(int rc) __attribute__((noreturn));
extern void (*__system_retAddr)(void);
PrintConsole *__real_consoleInit(gfxScreen_t screen, PrintConsole *console);

typedef struct {
    int stream;
    devoptab_t tee;
    const devoptab_t *forward;
} captured_stream;

static struct {
    rc3ds_log log;
    LightLock writers;
    captured_stream out;
    captured_stream err;
} output;

static struct {
    bool started;
    bool running;
    bool sockets_up;
    bool randomness_up;
    atomic_bool quitting;
    Thread thread;
    rc3ds_probe probe;
    rc3ds_pacer pacer;
    rc3ds_endpoint endpoint;
    rc3ds_keys keys;
    ctr_files card;
    rc3ds_file_system files;
    u8 name[NAME_CAPACITY];
    LightLock answering;
} probe;

static ssize_t record(captured_stream *stream, struct _reent *reent, void *file, const char *data,
                      size_t length)
{
    LightLock_Lock(&output.writers);
    rc3ds_log_write(&output.log, (const uint8_t *)data, length);
    LightLock_Unlock(&output.writers);
    if (stream->forward != NULL && stream->forward->write_r != NULL)
        return stream->forward->write_r(reent, file, data, length);
    return (ssize_t)length;
}

static ssize_t record_out(struct _reent *reent, void *file, const char *data, size_t length)
{
    return record(&output.out, reent, file, data, length);
}

static ssize_t record_err(struct _reent *reent, void *file, const char *data, size_t length)
{
    return record(&output.err, reent, file, data, length);
}

static void capture(captured_stream *stream,
                    ssize_t (*write)(struct _reent *, void *, const char *, size_t))
{
    const devoptab_t *current = devoptab_list[stream->stream];
    if (current == &stream->tee)
        return;
    stream->forward = current;
    if (current != NULL)
        stream->tee = *current;
    stream->tee.write_r = write;
    devoptab_list[stream->stream] = &stream->tee;
}

static void capture_output(void)
{
    capture(&output.out, record_out);
    capture(&output.err, record_err);
}

__attribute__((constructor)) static void capture_from_the_start(void)
{
    rc3ds_log_init(&output.log);
    LightLock_Init(&output.writers);
    output.out.stream = STD_OUT;
    output.err.stream = STD_ERR;
    capture_output();
    setvbuf(stdout, NULL, _IOLBF, BUFSIZ);
}

/* A launch from the agent returns to it on exit, and may ask for the first frame
   to hold. */
static void follow_the_launch(void)
{
    static u8 argument[DELIVER_ARGUMENT_SIZE];
    u8 hmac[DELIVER_HMAC_SIZE];
    u64 sender = 0;
    bool received = false;
    uint64_t agent = 0;
    uint8_t flags = 0;

    if (R_FAILED(APT_ReceiveDeliverArg(argument, sizeof argument, hmac, &sender, &received)) ||
        !received || !rc3ds_launch_argument_read(argument, sizeof argument, &agent, &flags))
        return;
    aptSetChainloader(agent, MEDIATYPE_SD);
    if (flags & RC3DS_LAUNCH_PAUSED)
        rc3ds_pacer_pause(&probe.pacer);
}

static Result start_sockets(u32 buffer_size)
{
    if (probe.sockets_up)
        return 0;
    u32 *buffer = ctr_room_take(buffer_size);
    if (buffer == NULL)
        return MAKERESULT(RL_PERMANENT, RS_OUTOFRESOURCE, RM_SOC, RD_OUT_OF_MEMORY);
    Result result = __real_socInit(buffer, buffer_size);
    probe.sockets_up = R_SUCCEEDED(result);
    return result;
}

/* Session nonces must not repeat, so the probe serves nothing without the console's
   randomness. */
static bool start_randomness(void)
{
    probe.randomness_up = R_SUCCEEDED(psInit());
    return probe.randomness_up;
}

static void stop_randomness(void)
{
    if (probe.randomness_up)
        psExit();
    probe.randomness_up = false;
}

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    (void)context;
    if (R_FAILED(PS_GenerateRandomBytes(out, size)))
        svcBreak(USERBREAK_PANIC);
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

static void lock_answers(void *context)
{
    LightLock *answering = context;
    if (LightLock_TryLock(answering) == 0)
        return;
    ctr_spare_hurry();
    LightLock_Lock(answering);
}

static void unlock_answers(void *context)
{
    LightLock_Unlock(context);
}

/* The serving thread goes before the game's main one, so it leaves the long work aside. */
static void run_large(void (*work)(void *context), void *context)
{
    if (threadGetCurrent() == probe.thread)
        ctr_spare_run(work, context);
    else
        work(context);
}

static void connection_closed(void *context)
{
    (void)context;
    ctr_stops_host_left();
    rc3ds_probe_host_leaves(&probe.probe);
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
                .console_id = rc3ds_keys_console_id(&probe.keys),
            },
        .security = rc3ds_keys_security(&probe.keys),
        .routes = probe.probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .name = {probe.name, (uint32_t)read_console_name()},
        .now_ms = now_ms,
        .connection_closed = connection_closed,
        .answering = {lock_answers, unlock_answers, &probe.answering},
        .run_large = run_large,
    };
    ctr_sockets_are_the_probes(true);
    bool opened = rc3ds_endpoint_open(&probe.endpoint, &config);
    ctr_sockets_are_the_probes(false);
    return opened;
}

static void serve(void *argument)
{
    (void)argument;
    ctr_sockets_are_the_probes(true);
    while (!atomic_load(&probe.quitting)) {
        int timeout_ms = ctr_spare_busy() ? SPARE_TIMEOUT_MS : STEP_TIMEOUT_MS;
        rc3ds_endpoint_step(&probe.endpoint, timeout_ms);
        rc3ds_probe_tend(&probe.probe);
    }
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

static void stop_serving(void)
{
    ctr_burst_close();
    ctr_spare_close();
    stop_sockets();
    stop_randomness();
}

/* Runs before libctru's own exit, so the port is free again when the agent starts. The
   thread keeps its stack unless it has ended: it may have crashed, or run this itself. */
static void shut_down(void)
{
    atomic_store(&probe.quitting, true);
    if (threadGetCurrent() != probe.thread && threadJoin(probe.thread, JOIN_TIMEOUT_NS) == 0)
        threadFree(probe.thread);
    rc3ds_endpoint_close_after_replies(&probe.endpoint, RC3DS_ENDPOINT_CLOSE_WAIT_MS);
    probe.running = false;
    stop_serving();
}

/* A crashed game leaves at once when nobody can read its report. */
static bool leave_after_crash(void)
{
    return !probe.running || rc3ds_probe_stop_requested(&probe.probe);
}

static void between_runs(const rc3ds_live_restart *restart)
{
    ctr_recording_start_again();
    ctr_live_apply(restart->copies);
    rc3ds_state_forget(rc3ds_game_state());
    rc3ds_input_play(ctr_input(), (rc3ds_span){0});
    rc3ds_pacer_init(&probe.pacer);
    if (restart->paused)
        rc3ds_pacer_pause(&probe.pacer);
    ctr_metrics_held();
}

static uint64_t draw_run(void)
{
    uint64_t run = 0;
    if (probe.randomness_up)
        random_bytes(NULL, (uint8_t *)&run, sizeof run);
    return run;
}

static void start(void)
{
    probe.started = true;
    ctr_room_open();
    ctr_crash_watch(leave_after_crash);
    ctr_restart_watch(&(ctr_restart_hooks){.between_runs = between_runs, .shut_down = shut_down});
    bool randomness = start_randomness();
    int priority = serving_priority();
    probe.files = ctr_file_system(&probe.card);
    rc3ds_probe_config config = {
        .log = &output.log,
        .screens = {ctr_screens_show, &probe.pacer, ctr_screens_allocate, ctr_screens_glance,
                    ctr_spare_open(priority)},
        .input = ctr_input(),
        .crash = ctr_crash(),
        .metrics = ctr_metrics(),
        .memory = {ctr_memory_status, NULL},
        .state = rc3ds_game_state(),
        .pacer = &probe.pacer,
        .live = ctr_live_port(draw_run()),
        .recording = ctr_recording_port(&probe.pacer),
        .profile = ctr_profile_port(),
        .stops = ctr_stops_port(&probe.pacer, leave_after_crash),
        .burst = ctr_burst_port(&probe.endpoint, priority),
        .files = &probe.files,
    };
    LightLock_Init(&probe.answering);
    ctr_frame_jobs_init();
    rc3ds_pacer_init(&probe.pacer);
    follow_the_launch();
    rc3ds_probe_init(&probe.probe, &config);
    atomic_init(&probe.quitting, false);
    rc3ds_keys_init(&probe.keys, "sdmc:", random_bytes);
    if (!randomness || R_FAILED(start_sockets(SOC_BUFFER_SIZE)) || !open_endpoint()) {
        stop_serving();
        return;
    }
    probe.thread = threadCreate(serve, NULL, THREAD_STACK_SIZE, priority, DEFAULT_CORE, false);
    if (probe.thread == NULL) {
        rc3ds_endpoint_close(&probe.endpoint);
        stop_serving();
        return;
    }
    probe.running = true;
    atexit(shut_down);
}

static bool end_requested(void)
{
    return ctr_restart_wanted() || (probe.running && rc3ds_probe_stop_requested(&probe.probe));
}

/* Holds the frame that starts until the host lets it run, the game is asked to
   stop, or libctru says the game must close. */
static bool hold(void)
{
    u64 held_since = ctr_clock_now();
    bool keep_running = true;
    ctr_metrics_held();
    while (keep_running && rc3ds_pacer_holding(&probe.pacer) && !end_requested()) {
        ctr_frame_jobs_between_frames();
        ctr_recording_go_if_asked();
        keep_running = __real_aptMainLoop();
        svcSleepThread(HOLD_POLL_NS);
    }
    ctr_clock_skip(ctr_clock_now() - held_since);
    return keep_running;
}

bool ctr_main_loop(void)
{
    ctr_trace_frame_ends();
    ctr_clock_enter_probe();
    uint32_t ended = rc3ds_pacer_started(&probe.pacer);
    ctr_recording_frame(ended);
    ctr_stops_frame(ended);
    ctr_frame_start_keep_stack();
    ctr_metrics_frame(ctr_recording_ended());
    rc3ds_state_frame(rc3ds_game_state(), ended);
    capture_output();
    if (!probe.started)
        start();
    ctr_frame_jobs_between_frames();
    ctr_recording_go_if_asked();
    ctr_metrics_wait_begin();
    bool keep_running = __real_aptMainLoop();
    if (keep_running && probe.running && rc3ds_pacer_frame(&probe.pacer))
        keep_running = hold();
    ctr_metrics_wait_end();
    ctr_clock_leave_probe();
    bool goes_on = keep_running && !end_requested();
    if (!goes_on)
        ctr_frame_start_forget();
    ctr_trace_frame_starts();
    return goes_on;
}

Result __wrap_socInit(u32 *context_addr, u32 context_size)
{
    (void)context_addr;
    return start_sockets(context_size);
}

Result __wrap_socExit(void)
{
    if (probe.running)
        return 0;
    stop_sockets();
    return 0;
}

__attribute__((noreturn)) void __wrap___libctru_exit(int rc)
{
    if (envIsHomebrew())
        __real___libctru_exit(rc);
    if (__system_retAddr != NULL)
        __system_retAddr();
    svcExitProcess();
}

PrintConsole *__wrap_consoleInit(gfxScreen_t screen, PrintConsole *console)
{
    PrintConsole *opened = __real_consoleInit(screen, console);
    capture_output();
    return opened;
}
