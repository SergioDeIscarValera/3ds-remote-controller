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

/* A game that links the probe. Its output is "probe simulator ready" and then
   "tick N" every 100 ms. It reads input every 10 ms, with no real input, and
   writes "scan N keys K touch X,Y circle X,Y" whenever what it reads changes.
   Its screens show the test pattern, and it records "stop" in events.log and
   exits when stopped. */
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

static uint64_t now_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000u + (uint64_t)now.tv_nsec / 1000000u;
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

int main(int argc, char **argv)
{
    static rc3ds_log log;
    static rc3ds_input input;
    static rc3ds_probe probe;
    static rc3ds_endpoint endpoint;
    uint16_t port;
    const char *directory;
    if (!simulator_arguments(argc, argv, &port, &directory))
        return 2;

    rc3ds_log_init(&log);
    rc3ds_input_init(&input, (rc3ds_lock){NULL, NULL, NULL});
    rc3ds_probe_config probe_config = {
        .log = &log,
        .screens = {test_screens_capture, NULL},
        .input = &input,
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
        rc3ds_endpoint_step(&endpoint, SCAN_MS);
        if (now_ms() >= next_scan) {
            scan_input(&input, &log);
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
