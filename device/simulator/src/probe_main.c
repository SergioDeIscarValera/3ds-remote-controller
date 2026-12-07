#define _POSIX_C_SOURCE 200809L

#include "arguments.h"
#include "rc3ds/endpoint.h"
#include "rc3ds/probe.h"
#include "test_screens.h"

#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define NAME "simulator"
#define TICK_MS 100
#define SCAN_MS 10
#define KEY_SELECT (1u << 2)
#define KEY_X (1u << 10)
#define KEY_Y (1u << 11)
#define BUSY_US 3000u
#define GPU_US_PER_FRAME 1000u
#define MICROSECONDS_PER_SECOND 1000000u
#define CODE_ADDRESS 0x00100000u
#define STACK_ADDRESS 0x0FFFFF00u
#define STACK_WORDS 16u

/* A game that links the probe. Its output is "probe simulator ready" and then
   "tick N" every 100 ms. It reads input every 10 ms, with no real input, and
   writes "scan N keys K touch X,Y circle X,Y" whenever what it reads changes.
   SELECT makes it crash as a data abort at address 0 and Y as a failed
   assertion; a crashed simulator stops ticking and reading input but keeps
   serving. Each read of input is a frame; X adds 3 ms of busy work to each,
   and the wait for requests counts as waiting for the display. Its GPU draws
   for 1 ms each frame, and its memory reads as fixed figures. Its screens show the test pattern, and it records "stop" in
   events.log and exits when stopped. */
static const rc3ds_identity IDENTITY = {
    .role = RC3DS_ROLE_PROBE,
    .build = 0,
    .title_id = 0x000400000F3D5B00,
};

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

    rc3ds_input_scan(input, &no_input);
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
    rc3ds_crash_record(crash, kind, 0, kind == RC3DS_CRASH_KIND_DATA_ABORT ? 0x805 : 0,
                       &registers, message, stack, sizeof stack);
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

int main(int argc, char **argv)
{
    static rc3ds_log log;
    static rc3ds_input input;
    static rc3ds_crash crashes;
    static rc3ds_metrics metrics;
    bool busy = false;
    uint32_t frames_drawn = 0;
    static rc3ds_probe probe;
    static rc3ds_endpoint endpoint;
    uint16_t port;
    const char *directory;
    if (!simulator_arguments(argc, argv, &port, &directory))
        return 2;

    rc3ds_log_init(&log);
    rc3ds_input_init(&input, (rc3ds_lock){NULL, NULL, NULL});
    rc3ds_crash_init(&crashes);
    rc3ds_metrics_init(&metrics, MICROSECONDS_PER_SECOND);
    rc3ds_probe_config probe_config = {
        .log = &log,
        .screens = {test_screens_capture, NULL},
        .input = &input,
        .crash = &crashes,
        .metrics = &metrics,
        .memory = {read_memory, NULL},
    };
    rc3ds_probe_init(&probe, &probe_config);
    rc3ds_endpoint_config config = {
        .bind_address = INADDR_LOOPBACK,
        .port = port,
        .identity = IDENTITY,
        .routes = probe.routes,
        .route_count = RC3DS_PROBE_ROUTE_COUNT,
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
    };
    if (!rc3ds_endpoint_open(&endpoint, &config) || !rc3ds_endpoint_discoverable(&endpoint)) {
        perror("listen");
        return 1;
    }
    printf("listening on 127.0.0.1:%u\n", rc3ds_endpoint_port(&endpoint));
    fflush(stdout);

    say(&log, "probe simulator ready\n");
    uint64_t next_tick = now_ms() + TICK_MS;
    uint64_t next_scan = now_ms() + SCAN_MS;
    for (unsigned tick = 1; !rc3ds_probe_stop_requested(&probe);) {
        rc3ds_metrics_wait_begin(&metrics, now_us());
        rc3ds_endpoint_step(&endpoint, SCAN_MS);
        rc3ds_metrics_wait_end(&metrics, now_us());
        if (rc3ds_crash_happened(&crashes))
            continue;
        if (now_ms() >= next_scan) {
            rc3ds_metrics_frame(&metrics, now_us(), frames_drawn++ * GPU_US_PER_FRAME);
            scan_input(&input, &log);
            crash_on_request(&input, &crashes);
            spend_cpu(&input, &busy);
            next_scan += SCAN_MS;
        }
        if (now_ms() >= next_tick) {
            char line[32];
            snprintf(line, sizeof line, "tick %u\n", tick++);
            say(&log, line);
            next_tick += TICK_MS;
        }
    }
    record(directory, "stop");
    rc3ds_endpoint_close(&endpoint);
    return 0;
}
