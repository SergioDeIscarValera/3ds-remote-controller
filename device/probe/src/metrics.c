#include "rc3ds/metrics.h"

#include <string.h>

#define MICROSECONDS_PER_SECOND 1000000u
#define MOST_REFRESHES UINT8_MAX

void rc3ds_metrics_init(rc3ds_metrics *metrics, uint64_t ticks_per_second)
{
    memset(metrics->frames, 0, sizeof metrics->frames);
    atomic_init(&metrics->reserved, 0);
    atomic_init(&metrics->recorded, 0);
    metrics->ticks_per_second = ticks_per_second;
    metrics->started = false;
    metrics->frame_start = 0;
    metrics->gpu_start_us = 0;
    metrics->waited = 0;
    metrics->wait_start = 0;
    metrics->wait_depth = 0;
    metrics->refreshed_at = 0;
    metrics->refreshes_due = 0;
    metrics->refreshes_taken = 0;
    metrics->held = false;
}

static uint32_t microseconds(const rc3ds_metrics *metrics, uint64_t ticks)
{
    uint64_t whole_seconds = ticks / metrics->ticks_per_second;
    uint64_t rest = ticks % metrics->ticks_per_second;
    uint64_t result = whole_seconds * MICROSECONDS_PER_SECOND +
                      rest * MICROSECONDS_PER_SECOND / metrics->ticks_per_second;
    return result > UINT32_MAX ? UINT32_MAX : (uint32_t)result;
}

static uint8_t counted(uint32_t refreshes)
{
    return (uint8_t)(refreshes < MOST_REFRESHES ? refreshes : MOST_REFRESHES);
}

void rc3ds_metrics_frame(rc3ds_metrics *metrics, uint64_t now, uint32_t gpu_total_us)
{
    if (metrics->wait_depth > 0)
        metrics->waited += now - metrics->wait_start;
    metrics->wait_depth = 0;
    if (metrics->started) {
        uint64_t frame = now - metrics->frame_start;
        uint64_t busy = frame > metrics->waited ? frame - metrics->waited : 0;
        uint32_t number = atomic_load(&metrics->recorded);
        atomic_store(&metrics->reserved, number + 1);
        metrics->frames[number % RC3DS_METRICS_FRAMES] = (rc3ds_paced_frame){
            .frame_us = microseconds(metrics, frame),
            .cpu_us = microseconds(metrics, busy),
            .gpu_us = gpu_total_us - metrics->gpu_start_us,
            .held = metrics->held ? 1 : 0,
            .due = counted(metrics->refreshes_due),
            .took = counted(metrics->refreshes_taken),
        };
        metrics->names[number % RC3DS_METRICS_FRAMES] = RC3DS_METRICS_NAMELESS;
        atomic_store(&metrics->recorded, number + 1);
    }
    metrics->started = true;
    metrics->frame_start = now;
    metrics->gpu_start_us = gpu_total_us;
    metrics->waited = 0;
    metrics->refreshes_due = 0;
    metrics->refreshes_taken = 0;
    metrics->held = false;
}

void rc3ds_metrics_name(rc3ds_metrics *metrics, uint32_t number)
{
    uint32_t recorded = atomic_load(&metrics->recorded);
    if (recorded > 0)
        metrics->names[(recorded - 1) % RC3DS_METRICS_FRAMES] = number;
}

void rc3ds_metrics_held(rc3ds_metrics *metrics)
{
    metrics->held = true;
}

void rc3ds_metrics_wait_begin(rc3ds_metrics *metrics, uint64_t now)
{
    if (metrics->wait_depth++ == 0)
        metrics->wait_start = now;
}

void rc3ds_metrics_wait_end(rc3ds_metrics *metrics, uint64_t now)
{
    if (metrics->wait_depth == 0)
        return;
    if (--metrics->wait_depth == 0)
        metrics->waited += now - metrics->wait_start;
}

/* Both times are those of a refresh, so what lies between them is a whole number of them. */
void rc3ds_metrics_refreshed(rc3ds_metrics *metrics, uint64_t now, uint32_t refreshes)
{
    if (now == metrics->refreshed_at)
        return;
    uint32_t between = microseconds(metrics, now - metrics->refreshed_at) / (RC3DS_REFRESH_US / 2u);
    metrics->refreshes_due += refreshes;
    metrics->refreshes_taken += metrics->refreshed_at == 0 ? refreshes : (between + 1u) / 2u;
    metrics->refreshed_at = now;
}

static uint32_t oldest_kept(uint32_t recorded)
{
    return recorded > RC3DS_METRICS_FRAMES ? recorded - RC3DS_METRICS_FRAMES : 0;
}

uint32_t rc3ds_metrics_read(rc3ds_metrics *metrics, uint32_t cursor, rc3ds_paced_frame *out,
                            uint32_t capacity, uint32_t *start)
{
    uint32_t end = atomic_load(&metrics->recorded);
    uint32_t first = cursor > end || cursor < oldest_kept(end) ? oldest_kept(end) : cursor;
    uint32_t count = end - first < capacity ? end - first : capacity;

    for (uint32_t index = 0; index < count; index++)
        out[index] = metrics->frames[(first + index) % RC3DS_METRICS_FRAMES];

    /* Frames recorded meanwhile overwrote the oldest ones copied. */
    uint32_t still_valid = oldest_kept(atomic_load(&metrics->reserved));
    if (first < still_valid) {
        uint32_t lost = still_valid - first < count ? still_valid - first : count;
        memmove(out, out + lost, (size_t)(count - lost) * sizeof *out);
        first += lost;
        count -= lost;
    }
    *start = first;
    return count;
}

rc3ds_slowest_frame_response rc3ds_metrics_slowest(rc3ds_metrics *metrics, uint32_t first,
                                                   uint32_t last)
{
    rc3ds_slowest_frame_response slowest = {0};
    uint32_t earliest = RC3DS_METRICS_NAMELESS;
    for (uint32_t end = atomic_load(&metrics->recorded);
         end > oldest_kept(atomic_load(&metrics->reserved)); end--) {
        uint32_t name = metrics->names[(end - 1) % RC3DS_METRICS_FRAMES];
        rc3ds_paced_frame frame = metrics->frames[(end - 1) % RC3DS_METRICS_FRAMES];
        if (name >= earliest)
            continue;
        earliest = name;
        if (frame.held != 0 || name < first || name > last)
            continue;
        slowest.timed++;
        if (slowest.timed == 1 || frame.cpu_us > slowest.cpu_us) {
            slowest.frame = name;
            slowest.cpu_us = frame.cpu_us;
        }
    }
    return slowest;
}
