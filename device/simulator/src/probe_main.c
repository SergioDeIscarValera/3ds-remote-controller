#define _POSIX_C_SOURCE 200809L

#include "arguments.h"
#include "game_burst.h"
#include "game_memory.h"
#include "game_recording.h"
#include "game_stops.h"
#include "game_trace.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/game_state.h"
#include "rc3ds/keys.h"
#include "rc3ds/probe.h"
#include "rc3ds_game.h"
#include "stdio_file_system.h"
#include "test_screens.h"

#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define NAME "simulator"
#define TICK_MS 100
#define SCAN_MS 10
#define KEY_A (1u << 0)
#define KEY_SELECT (1u << 2)
#define KEY_X (1u << 10)
#define KEY_Y (1u << 11)
#define BUSY_US 3000u
#define GPU_US_PER_FRAME 1000u
#define MICROSECONDS_PER_SECOND 1000000u
#define CODE_ADDRESS 0x00100000u
#define STACK_ADDRESS 0x0FFFFF00u
#define STACK_WORDS 16u

/* A game that links the probe. Its output is "probe simulator ready" and then "tick N" every 100
   ms. It reads input every 10 ms, with no real input, and writes "scan N keys K touch X,Y circle
   X,Y" whenever what it reads changes. SELECT makes it crash as a data abort at address 0 and Y
   as a failed assertion; a crashed simulator stops ticking and reading input but keeps serving.
   Each read of input is a frame; X adds 3 ms of busy work to each, and the wait for requests
   counts as waiting for the display. Its GPU draws for 1 ms each frame, and its memory reads as
   fixed figures. Its screens show the test pattern, marked with its frames while it is recorded
   and in a burst, and it records "stop" in events.log and exits when stopped. It watches the
   frames it drew as "frames", the times A was pressed as "a_presses", whether X is on as "busy",
   1.5 as "speed", and "title" as "scene" until A is first pressed, then "playing". Paused or
   stepped, it holds at the start of a frame and goes on serving. A host that changes the game
   while it runs finds the memory game_memory.h describes; a crashed simulator that is resumed
   ticks and reads input again, and one that starts over also has its first values. What it
   watches and that memory can be recorded, and taken back to an earlier frame. */
enum { SD_PATH_CAPACITY = 512 };

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    (void)context;
    FILE *source = fopen("/dev/urandom", "rb");
    if (source == NULL || fread(out, 1, size, source) != size)
        abort();
    fclose(source);
}

static void record(const char *directory, const char *event)
{
    char path[1024];
    snprintf(path, sizeof path, "%s/events.log", directory);
    FILE *log = fopen(path, "a");
    if (log == NULL)
        return;
    fprintf(log, "%s\n", event);
    fclose(log);
}

static void say(rc3ds_log *log, const char *text)
{
    rc3ds_log_write(log, (const uint8_t *)text, strlen(text));
}

static uint64_t now_us(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * MICROSECONDS_PER_SECOND + (uint64_t)now.tv_nsec / 1000u;
}

static uint64_t now_ms(void)
{
    return now_us() / 1000u;
}

static void read_memory(void *context, rc3ds_memory_status_response *out)
{
    (void)context;
    *out = (rc3ds_memory_status_response){
        .heap_used = 577384,
        .heap_size = 24u << 20,
        .linear_free = 31941632,
        .linear_size = 32u << 20,
        .vram_free = 5715456,
    };
}

typedef struct {
    uint32_t frames;
    int32_t a_presses;
    bool busy;
    float speed;
    char scene[8];
} game;

static void watch(game *values)
{
    rc3ds_watch_u32("frames", &values->frames);
    rc3ds_watch_i32("a_presses", &values->a_presses);
    rc3ds_watch_bool("busy", &values->busy);
    rc3ds_watch_float("speed", &values->speed);
    rc3ds_watch_text("scene", values->scene, sizeof values->scene);
}

typedef struct {
    rc3ds_log log;
    rc3ds_input input;
    rc3ds_crash crashes;
    rc3ds_metrics metrics;
    rc3ds_pacer pacer;
    game values;
    bool holding;
} simulation;

static const game FIRST_VALUES = {.speed = 1.5f, .scene = "title"};

static void start_over(rc3ds_pacer *pacer, bool paused, game *values)
{
    *values = FIRST_VALUES;
    rc3ds_state_forget(rc3ds_game_state());
    watch(values);
    game_recording_start_again();
    rc3ds_pacer_init(pacer);
    if (paused)
        rc3ds_pacer_pause(pacer);
}

static void play(const rc3ds_input *input, game *values)
{
    if (!(rc3ds_input_down(input) & KEY_A))
        return;
    values->a_presses++;
    snprintf(values->scene, sizeof values->scene, "playing");
}

static void spend_cpu(const rc3ds_input *input, bool *busy)
{
    if (rc3ds_input_down(input) & KEY_X)
        *busy = !*busy;
    if (!*busy)
        return;
    uint64_t until = now_us() + BUSY_US;
    while (now_us() < until)
        ;
}

static void scan_input(rc3ds_input *input, rc3ds_log *log)
{
    static const rc3ds_pad no_input = {0};
    rc3ds_pad before = *rc3ds_input_pad(input);
    uint32_t remaining = 0;
    uint32_t scans = 0;

    game_recording_scan(&no_input);
    const rc3ds_pad *now = rc3ds_input_pad(input);
    if (memcmp(&before, now, sizeof before) == 0)
        return;
    rc3ds_input_progress(input, &remaining, &scans);
    char line[96];
    snprintf(line, sizeof line, "scan %u keys 0x%08X touch %u,%u circle %d,%d\n", (unsigned)scans,
             (unsigned)now->held, now->touch_x, now->touch_y, now->circle_x, now->circle_y);
    say(log, line);
}

/* Registers and a stack as a real crash in the code at CODE_ADDRESS would leave
   them: every fourth stack word is a return address into that code. */
static void crash(rc3ds_crash *crash, uint8_t kind, const char *message)
{
    rc3ds_registers registers = {
        .sp = STACK_ADDRESS,
        .lr = CODE_ADDRESS + 0x1A4,
        .pc = CODE_ADDRESS + 0x2C8,
        .cpsr = 0x60000010u,
    };
    for (uint32_t index = 0; index < 13; index++)
        registers.r[index] = index * 0x11111111u;
    uint8_t stack[STACK_WORDS * 4];
    for (uint32_t word = 0; word < STACK_WORDS; word++) {
        uint32_t value = word % 4 == 3 ? CODE_ADDRESS + 0x100 * word : word;
        for (uint32_t byte = 0; byte < 4; byte++)
            stack[word * 4 + byte] = (uint8_t)(value >> (8 * byte));
    }
    rc3ds_crash_record(crash, kind, 0, kind == RC3DS_CRASH_KIND_DATA_ABORT ? 0x805 : 0, &registers,
                       message, stack, sizeof stack);
}

static void crash_on_request(const rc3ds_input *input, rc3ds_crash *crashes)
{
    uint32_t pressed = rc3ds_input_down(input);
    if (pressed & KEY_SELECT)
        crash(crashes, RC3DS_CRASH_KIND_DATA_ABORT, NULL);
    else if (pressed & KEY_Y)
        crash(crashes, RC3DS_CRASH_KIND_ASSERTION,
              "assertion \"tick < 3\" failed: file \"probe_main.c\", line 1");
}

static rc3ds_recording_port open_recording(const rc3ds_live_port *live, game *values,
                                           rc3ds_input *input, rc3ds_pacer *pacer,
                                           rc3ds_crash *crashes)
{
    rc3ds_memory_range memory[GAME_MEMORY_RANGES_MOST + 1];
    uint32_t count = game_memory_ranges(memory);
    memory[count++] = (rc3ds_memory_range){(uint8_t *)values, sizeof *values};
    return game_recording_open(&(recorded_game){
        .memory = {memory, count},
        .live = live,
        .input = input,
        .pacer = pacer,
        .crash = crashes,
    });
}

/* The game comes to the start of a frame, and runs it unless it holds there. */
static void run_frame(simulation *sim)
{
    if (!sim->holding) {
        uint32_t ended = game_recording_records();
        game_recording_frame();
        rc3ds_metrics_frame(&sim->metrics, now_us(), sim->values.frames * GPU_US_PER_FRAME);
        rc3ds_metrics_name(&sim->metrics, ended);
        rc3ds_state_frame(rc3ds_game_state(), rc3ds_pacer_started(&sim->pacer));
        sim->holding = rc3ds_pacer_frame(&sim->pacer);
        if (sim->holding)
            rc3ds_metrics_held(&sim->metrics);
    }
    if (sim->holding)
        sim->holding = rc3ds_pacer_holding(&sim->pacer);
    if (!sim->holding) {
        sim->values.frames++;
        game_trace_frame(sim->values.frames);
        scan_input(&sim->input, &sim->log);
        crash_on_request(&sim->input, &sim->crashes);
        spend_cpu(&sim->input, &sim->values.busy);
        play(&sim->input, &sim->values);
        game_burst_presented(sim->values.frames, now_us());
    }
}

/* A picture waits for the last frames that the game was told to run. */
static uint32_t show_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    simulation *sim = context;
    while (rc3ds_pacer_ends_a_step(&sim->pacer) && !rc3ds_crash_happened(&sim->crashes))
        run_frame(sim);
    test_screens_show(game_recording_started() ? &sim->values.frames : NULL, read, reader);
    return 0;
}

/* Work for the time that the game leaves over lets one more request go first. */
static struct {
    void (*work)(void *context);
    void *context;
    bool let_one_go;
} put_off;

static void put_work_off(void (*work)(void *context), void *context)
{
    put_off.work = work;
    put_off.context = context;
    put_off.let_one_go = false;
}

static void do_the_work_left(void)
{
    void (*work)(void *context) = put_off.work;
    put_off.work = NULL;
    if (work != NULL)
        work(put_off.context);
}

static void do_work_in_its_turn(void)
{
    if (put_off.let_one_go)
        do_the_work_left();
    put_off.let_one_go = true;
}

static void host_leaves(void *probe)
{
    rc3ds_probe_host_leaves(probe);
}

static uint32_t glance_at_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    simulation *sim = context;
    test_screens_show(game_recording_started() ? &sim->values.frames : NULL, read, reader);
    return 0;
}

int main(int argc, char **argv)
{
    static simulation sim;
    bool paused = false;
    static rc3ds_probe probe;
    static rc3ds_endpoint endpoint;
    static rc3ds_keys keys;
    static char sd[SD_PATH_CAPACITY];
    static rc3ds_stdio_files card = {.root = sd};
    static rc3ds_file_system files;
    uint16_t port;
    const char *directory;
    if (!simulator_arguments(argc, argv, &port, &directory))
        return 2;

    snprintf(sd, sizeof sd, "%s/sd", directory);
    files = rc3ds_stdio_file_system(&card);
    rc3ds_log_init(&sim.log);
    rc3ds_input_init(&sim.input, (rc3ds_lock){NULL, NULL, NULL});
    rc3ds_crash_init(&sim.crashes);
    rc3ds_metrics_init(&sim.metrics, MICROSECONDS_PER_SECOND);
    static const rc3ds_spare_time spare = {put_work_off, do_the_work_left};
    static rc3ds_live_port live;
    live = game_memory_open(directory, &sim.crashes);
    rc3ds_probe_config probe_config = {
        .log = &sim.log,
        .screens = {show_screens, &sim, malloc, glance_at_screens, &spare},
        .input = &sim.input,
        .crash = &sim.crashes,
        .metrics = &sim.metrics,
        .memory = {read_memory, NULL},
        .state = rc3ds_game_state(),
        .pacer = &sim.pacer,
        .live = live,
        .recording = open_recording(&live, &sim.values, &sim.input, &sim.pacer, &sim.crashes),
        .profile = game_trace_open(&live),
        .stops = game_stops_open(),
        .burst = game_burst_open(&endpoint),
        .files = &files,
    };
    start_over(&sim.pacer, false, &sim.values);
    rc3ds_probe_init(&probe, &probe_config);
    rc3ds_keys_init(&keys, sd, random_bytes);
    rc3ds_endpoint_config config = {
        .bind_address = INADDR_LOOPBACK,
        .port = port,
        .identity =
            {
                .role = RC3DS_ROLE_PROBE,
                .title_id = 0x000400000F3D5B00,
                .console_id = rc3ds_keys_console_id(&keys),
            },
        .security = rc3ds_keys_security(&keys),
        .routes = probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
        .context = &probe,
        .connection_closed = host_leaves,
    };
    if (!rc3ds_endpoint_open(&endpoint, &config) || !rc3ds_endpoint_discoverable(&endpoint)) {
        perror("listen");
        return 1;
    }
    printf("listening on 127.0.0.1:%u\n", rc3ds_endpoint_port(&endpoint));
    fflush(stdout);

    say(&sim.log, "probe simulator ready\n");
    uint64_t next_tick = now_ms() + TICK_MS;
    uint64_t next_scan = now_ms() + SCAN_MS;
    for (unsigned tick = 1; !rc3ds_probe_stop_requested(&probe);) {
        rc3ds_metrics_wait_begin(&sim.metrics, now_us());
        rc3ds_endpoint_step(&endpoint, SCAN_MS);
        do_work_in_its_turn();
        rc3ds_probe_tend(&probe);
        rc3ds_metrics_wait_end(&sim.metrics, now_us());
        if (rc3ds_crash_happened(&sim.crashes))
            continue;
        if (game_memory_started_over(&paused)) {
            start_over(&sim.pacer, paused, &sim.values);
            sim.holding = false;
        }
        if (game_recording_went())
            sim.holding = false;
        if (now_ms() >= next_scan) {
            next_scan += SCAN_MS;
            rc3ds_metrics_refreshed(&sim.metrics, now_us(), 1);
            run_frame(&sim);
        }
        if (now_ms() >= next_tick) {
            char line[32];
            snprintf(line, sizeof line, "tick %u\n", tick++);
            say(&sim.log, line);
            next_tick += TICK_MS;
        }
    }
    record(directory, "stop");
    rc3ds_endpoint_close(&endpoint);
    return 0;
}
