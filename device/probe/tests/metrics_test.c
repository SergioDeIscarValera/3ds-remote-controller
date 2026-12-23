#include "check.h"
#include "rc3ds/metrics.h"

/* A clock of one tick per microsecond keeps the expected values readable. */
#define TICKS_PER_SECOND 1000000u

static rc3ds_metrics metrics;
static rc3ds_paced_frame out[RC3DS_METRICS_FRAMES];

static uint32_t read_all(uint32_t cursor, uint32_t *start)
{
    return rc3ds_metrics_read(&metrics, cursor, out, RC3DS_METRICS_FRAMES, start);
}

static void frames(uint32_t count, uint64_t *now, uint64_t length)
{
    for (uint32_t index = 0; index < count; index++) {
        rc3ds_metrics_frame(&metrics, *now, 0);
        *now += length;
    }
}

static void the_first_mark_only_starts_a_frame(void)
{
    uint32_t start = 99;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 500, 0);

    CHECK(read_all(0, &start) == 0 && start == 0);
}

static void a_frame_is_the_time_between_marks_less_its_waits(void)
{
    uint32_t start = 99;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 1000, 0);
    rc3ds_metrics_wait_begin(&metrics, 3000);
    rc3ds_metrics_wait_end(&metrics, 10000);
    rc3ds_metrics_wait_begin(&metrics, 12000);
    rc3ds_metrics_wait_end(&metrics, 15000);
    rc3ds_metrics_frame(&metrics, 17700, 0);

    CHECK(read_all(0, &start) == 1 && start == 0);
    CHECK(out[0].frame_us == 16700 && out[0].cpu_us == 6700);
}

static void a_wait_inside_a_wait_counts_once(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_wait_begin(&metrics, 1000);
    rc3ds_metrics_wait_begin(&metrics, 2000);
    rc3ds_metrics_wait_end(&metrics, 3000);
    rc3ds_metrics_wait_end(&metrics, 5000);
    rc3ds_metrics_wait_end(&metrics, 6000);
    rc3ds_metrics_frame(&metrics, 10000, 0);

    CHECK(read_all(0, &start) == 1);
    CHECK(out[0].frame_us == 10000 && out[0].cpu_us == 6000);
}

static void a_wait_left_open_ends_with_its_frame(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_wait_begin(&metrics, 6000);
    rc3ds_metrics_frame(&metrics, 10000, 0);
    rc3ds_metrics_wait_begin(&metrics, 12000);
    rc3ds_metrics_wait_end(&metrics, 13000);
    rc3ds_metrics_frame(&metrics, 20000, 0);

    CHECK(read_all(0, &start) == 2);
    CHECK(out[0].frame_us == 10000 && out[0].cpu_us == 6000);
    CHECK(out[1].frame_us == 10000 && out[1].cpu_us == 9000);
}

static void ticks_become_microseconds(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, 268111856u);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_frame(&metrics, 268111856u / 60u, 0);

    CHECK(read_all(0, &start) == 1);
    CHECK(out[0].frame_us == 16666 && out[0].cpu_us == 16666);
}

static void a_frame_too_long_to_count_is_kept_at_the_most(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_frame(&metrics, 5000000000ull, 0);

    CHECK(read_all(0, &start) == 1 && out[0].frame_us == UINT32_MAX);
}

static void a_game_that_shows_every_other_refresh_is_in_time(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    for (uint64_t frame = 1; frame <= 4; frame++) {
        rc3ds_metrics_frame(&metrics, frame * 2 * RC3DS_REFRESH_US + 700, 0);
        rc3ds_metrics_refreshed(&metrics, (frame + 1) * 2 * RC3DS_REFRESH_US, 2);
    }

    CHECK(read_all(0, &start) == 3);
    CHECK(out[0].due == 2 && out[0].took == 2);
    CHECK(out[2].due == 2 && out[2].took == 2);
}

static void a_frame_takes_the_refreshes_since_the_last_that_was_waited_for(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_refreshed(&metrics, 10000, 1);
    rc3ds_metrics_frame(&metrics, 12000, 0);
    rc3ds_metrics_refreshed(&metrics, 10000 + 3 * RC3DS_REFRESH_US + 400, 1);
    rc3ds_metrics_frame(&metrics, 70000, 0);
    rc3ds_metrics_frame(&metrics, 80000, 0);

    CHECK(read_all(0, &start) == 3);
    CHECK(out[0].due == 1 && out[0].took == 1);
    CHECK(out[1].due == 1 && out[1].took == 3);
    CHECK(out[2].due == 0 && out[2].took == 0);
}

static void a_refresh_told_twice_counts_once(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_refreshed(&metrics, 10000, 1);
    rc3ds_metrics_refreshed(&metrics, 10000, 1);
    rc3ds_metrics_frame(&metrics, 12000, 0);

    CHECK(read_all(0, &start) == 1 && out[0].due == 1 && out[0].took == 1);
}

static void more_refreshes_than_a_byte_holds_are_kept_at_the_most(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_refreshed(&metrics, 10000, 1);
    rc3ds_metrics_refreshed(&metrics, 60 * TICKS_PER_SECOND, 1);
    rc3ds_metrics_frame(&metrics, 61 * TICKS_PER_SECOND, 0);

    CHECK(read_all(0, &start) == 1 && out[0].due == 2 && out[0].took == UINT8_MAX);
}

static void reading_from_a_cursor_returns_the_frames_after_it(void)
{
    uint64_t now = 0;
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    frames(1, &now, 100);
    for (uint32_t frame = 0; frame < 5; frame++)
        frames(1, &now, 100 + frame);

    CHECK(read_all(3, &start) == 2 && start == 3);
    CHECK(out[0].frame_us == 102 && out[1].frame_us == 103);
    CHECK(rc3ds_metrics_read(&metrics, 0, out, 2, &start) == 2 && start == 0);
    CHECK(out[1].frame_us == 100);
}

static void overwritten_frames_move_the_start_on(void)
{
    uint64_t now = 0;
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    frames(RC3DS_METRICS_FRAMES + 11, &now, 10);

    CHECK(read_all(0, &start) == RC3DS_METRICS_FRAMES && start == 10);
}

static void a_cursor_beyond_the_last_frame_reads_from_the_oldest(void)
{
    uint64_t now = 0;
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    frames(4, &now, 10);

    CHECK(read_all(5000, &start) == 3 && start == 0);
}

static void gpu_time_is_the_change_in_its_total_across_a_wrap(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, UINT32_MAX - 6999);
    rc3ds_metrics_frame(&metrics, 16000, UINT32_MAX - 99);
    rc3ds_metrics_frame(&metrics, 32000, 900);

    CHECK(read_all(0, &start) == 2);
    CHECK(out[0].gpu_us == 6900);
    CHECK(out[1].gpu_us == 1000);
}

static void only_the_frame_held_for_stepping_is_marked(void)
{
    uint32_t start = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);

    rc3ds_metrics_frame(&metrics, 0, 0);
    rc3ds_metrics_held(&metrics);
    rc3ds_metrics_frame(&metrics, 900000, 0);
    rc3ds_metrics_frame(&metrics, 916700, 0);

    CHECK(read_all(0, &start) == 2);
    CHECK(out[0].held == 1 && out[0].frame_us == 900000);
    CHECK(out[1].held == 0 && out[1].frame_us == 16700);
}

static void recorded_frame(uint32_t number, uint32_t cpu, uint64_t *now)
{
    *now += cpu;
    rc3ds_metrics_frame(&metrics, *now, 0);
    rc3ds_metrics_name(&metrics, number);
}

static void the_slowest_frame_is_found_by_its_number_in_the_recording(void)
{
    uint64_t now = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    rc3ds_metrics_frame(&metrics, now, 0);

    recorded_frame(40, 9000, &now);
    recorded_frame(41, 3000, &now);
    recorded_frame(42, 7000, &now);
    recorded_frame(43, 2000, &now);

    rc3ds_slowest_frame_response all = rc3ds_metrics_slowest(&metrics, 0, 43);
    rc3ds_slowest_frame_response late = rc3ds_metrics_slowest(&metrics, 41, 43);
    CHECK(all.frame == 40 && all.cpu_us == 9000 && all.timed == 4);
    CHECK(late.frame == 42 && late.cpu_us == 7000 && late.timed == 3);
    CHECK(rc3ds_metrics_slowest(&metrics, 44, 90).timed == 0);
}

static void a_frame_that_was_held_or_replayed_is_not_the_slowest(void)
{
    uint64_t now = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    rc3ds_metrics_frame(&metrics, now, 0);

    recorded_frame(1, 2000, &now);
    rc3ds_metrics_held(&metrics);
    recorded_frame(2, 9000, &now);
    recorded_frame(RC3DS_METRICS_NAMELESS, 8000, &now);

    rc3ds_slowest_frame_response slowest = rc3ds_metrics_slowest(&metrics, 0, 9);
    CHECK(slowest.frame == 1 && slowest.cpu_us == 2000 && slowest.timed == 1);
}

static void a_frame_that_the_game_went_back_from_is_forgotten(void)
{
    uint64_t now = 0;
    rc3ds_metrics_init(&metrics, TICKS_PER_SECOND);
    rc3ds_metrics_frame(&metrics, now, 0);

    recorded_frame(1, 2000, &now);
    recorded_frame(2, 9000, &now);
    recorded_frame(3, 9500, &now);
    recorded_frame(2, 3000, &now);

    rc3ds_slowest_frame_response slowest = rc3ds_metrics_slowest(&metrics, 0, 9);
    CHECK(slowest.frame == 2 && slowest.cpu_us == 3000 && slowest.timed == 2);
}

int main(void)
{
    RUN(the_first_mark_only_starts_a_frame);
    RUN(a_frame_is_the_time_between_marks_less_its_waits);
    RUN(a_wait_inside_a_wait_counts_once);
    RUN(a_wait_left_open_ends_with_its_frame);
    RUN(ticks_become_microseconds);
    RUN(a_frame_too_long_to_count_is_kept_at_the_most);
    RUN(a_game_that_shows_every_other_refresh_is_in_time);
    RUN(a_frame_takes_the_refreshes_since_the_last_that_was_waited_for);
    RUN(a_refresh_told_twice_counts_once);
    RUN(more_refreshes_than_a_byte_holds_are_kept_at_the_most);
    RUN(reading_from_a_cursor_returns_the_frames_after_it);
    RUN(overwritten_frames_move_the_start_on);
    RUN(a_cursor_beyond_the_last_frame_reads_from_the_oldest);
    RUN(gpu_time_is_the_change_in_its_total_across_a_wrap);
    RUN(only_the_frame_held_for_stepping_is_marked);
    RUN(the_slowest_frame_is_found_by_its_number_in_the_recording);
    RUN(a_frame_that_was_held_or_replayed_is_not_the_slowest);
    RUN(a_frame_that_the_game_went_back_from_is_forgotten);
    return check_failures == 0 ? 0 : 1;
}
