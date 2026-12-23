#ifndef RC3DS_METRICS_H
#define RC3DS_METRICS_H

#include "rc3ds/messages.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define RC3DS_METRICS_FRAMES 1024u
#define RC3DS_METRICS_NAMELESS UINT32_MAX
#define RC3DS_REFRESH_US 16713u

/* The last RC3DS_METRICS_FRAMES frames of the game, numbered by how many came
   before them. The game's main thread marks each frame and each wait; another
   thread may read meanwhile without a lock, as with the log. Times come in
   ticks of a clock the caller chooses and are kept in microseconds; GPU time
   comes as a running total in microseconds that may wrap around. */
typedef struct {
    rc3ds_paced_frame frames[RC3DS_METRICS_FRAMES];
    uint32_t names[RC3DS_METRICS_FRAMES];
    atomic_uint_least32_t reserved;
    atomic_uint_least32_t recorded;
    uint64_t ticks_per_second;
    bool started;
    uint64_t frame_start;
    uint32_t gpu_start_us;
    uint64_t waited;
    uint64_t wait_start;
    uint32_t wait_depth;
    uint64_t refreshed_at;
    uint32_t refreshes_due;
    uint32_t refreshes_taken;
    bool held;
} rc3ds_metrics;

void rc3ds_metrics_init(rc3ds_metrics *metrics, uint64_t ticks_per_second);

/* A new frame starts at now, with gpu_total_us of GPU time so far; the one
   before it, if any, is recorded. */
void rc3ds_metrics_frame(rc3ds_metrics *metrics, uint64_t now, uint32_t gpu_total_us);

/* A recording has the frame recorded last as number, or not at all when it is
   RC3DS_METRICS_NAMELESS, as it is until this is called. */
void rc3ds_metrics_name(rc3ds_metrics *metrics, uint32_t number);

/* The current frame was held for stepping, so its times say nothing about the game. */
void rc3ds_metrics_held(rc3ds_metrics *metrics);

/* The main thread waits from begin to end; waits inside a wait count once. A game taken
   back to a frame while it waits never ends that wait: the frame does. */
void rc3ds_metrics_wait_begin(rc3ds_metrics *metrics, uint64_t now);
void rc3ds_metrics_wait_end(rc3ds_metrics *metrics, uint64_t now);

/* The game waited for as many refreshes of the screen, the last of which came at now. */
void rc3ds_metrics_refreshed(rc3ds_metrics *metrics, uint64_t now, uint32_t refreshes);

/* Copies up to capacity frames from cursor on and returns how many. *start
   follows the log's rules: later than cursor when older frames were
   overwritten, the oldest kept frame when cursor lies beyond the last. */
uint32_t rc3ds_metrics_read(rc3ds_metrics *metrics, uint32_t cursor, rc3ds_paced_frame *out,
                            uint32_t capacity, uint32_t *start);

/* Of the frames of the recording from first to last, the one that kept the CPU busy for
   longest. A number that came again, after the game went back and on from there, is the
   later frame. */
rc3ds_slowest_frame_response rc3ds_metrics_slowest(rc3ds_metrics *metrics, uint32_t first,
                                                   uint32_t last);

#endif
