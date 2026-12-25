#include "check.h"
#include "rc3ds/pacer.h"

#include <threads.h>

#define STEPS 20000u

static rc3ds_pacer pacer;

/* Starts frames until one holds, and returns how many ran without holding. */
static uint32_t frames_until_held(uint32_t most)
{
    for (uint32_t ran = 0; ran < most; ran++)
        if (rc3ds_pacer_frame(&pacer))
            return ran;
    return most;
}

static void a_game_runs_freely_at_first(void)
{
    rc3ds_pacer_init(&pacer);

    CHECK(frames_until_held(100) == 100);
    rc3ds_pacer_status status = rc3ds_pacer_status_now(&pacer);
    CHECK(!status.held && status.frame == 99 && status.to_run == RC3DS_PACER_FREE);
}

static void a_pause_holds_at_the_next_frame_until_told_otherwise(void)
{
    rc3ds_pacer_init(&pacer);
    frames_until_held(3);

    rc3ds_pacer_pause(&pacer);

    CHECK(rc3ds_pacer_frame(&pacer));
    CHECK(rc3ds_pacer_holding(&pacer) && rc3ds_pacer_holding(&pacer));
    rc3ds_pacer_status status = rc3ds_pacer_status_now(&pacer);
    CHECK(status.held && status.frame == 3 && status.to_run == 0);
    rc3ds_pacer_run(&pacer);
    CHECK(!rc3ds_pacer_holding(&pacer));
    CHECK(!rc3ds_pacer_status_now(&pacer).held);
    CHECK(frames_until_held(10) == 10);
}

static void a_step_from_a_hold_runs_that_many_frames_and_holds_again(void)
{
    rc3ds_pacer_init(&pacer);
    rc3ds_pacer_pause(&pacer);
    CHECK(rc3ds_pacer_frame(&pacer));

    rc3ds_pacer_step(&pacer, 3);

    CHECK(!rc3ds_pacer_holding(&pacer));
    CHECK(frames_until_held(10) == 2);
    rc3ds_pacer_status status = rc3ds_pacer_status_now(&pacer);
    CHECK(status.held && status.frame == 3 && status.to_run == 0);
}

static void a_game_steps_until_the_last_of_its_frames_starts(void)
{
    rc3ds_pacer_init(&pacer);
    CHECK(!rc3ds_pacer_ends_a_step(&pacer));
    rc3ds_pacer_step(&pacer, 2);
    CHECK(rc3ds_pacer_ends_a_step(&pacer));
    CHECK(!rc3ds_pacer_frame(&pacer) && rc3ds_pacer_ends_a_step(&pacer));
    CHECK(!rc3ds_pacer_frame(&pacer) && !rc3ds_pacer_ends_a_step(&pacer));
    CHECK(rc3ds_pacer_frame(&pacer) && !rc3ds_pacer_ends_a_step(&pacer));
}

static void a_long_step_ends_only_with_its_last_frames(void)
{
    rc3ds_pacer_init(&pacer);
    rc3ds_pacer_step(&pacer, RC3DS_PACER_FREE - 1);
    CHECK(!rc3ds_pacer_ends_a_step(&pacer));
    rc3ds_pacer_step(&pacer, RC3DS_PACER_SHORT_STEP + 1);
    CHECK(!rc3ds_pacer_ends_a_step(&pacer));
    CHECK(!rc3ds_pacer_frame(&pacer) && rc3ds_pacer_ends_a_step(&pacer));
}

static void a_step_while_running_counts_from_the_next_frame(void)
{
    rc3ds_pacer_init(&pacer);
    frames_until_held(5);

    rc3ds_pacer_step(&pacer, 4);

    CHECK(frames_until_held(10) == 4);
    CHECK(rc3ds_pacer_status_now(&pacer).frame == 9);
}

static void a_step_in_a_hurry_is_one_until_the_next_order(void)
{
    rc3ds_pacer_init(&pacer);
    CHECK(!rc3ds_pacer_hurries(&pacer));

    rc3ds_pacer_hurry(&pacer, 3);
    CHECK(rc3ds_pacer_hurries(&pacer) && frames_until_held(10) == 3);
    CHECK(rc3ds_pacer_hurries(&pacer));

    rc3ds_pacer_step(&pacer, 1);
    CHECK(!rc3ds_pacer_hurries(&pacer));
}

static void a_new_order_replaces_the_one_before(void)
{
    rc3ds_pacer_init(&pacer);
    rc3ds_pacer_step(&pacer, 50);
    frames_until_held(5);

    rc3ds_pacer_step(&pacer, 2);

    CHECK(frames_until_held(10) == 2);
}

static atomic_bool game_over;

static int play(void *argument)
{
    (void)argument;
    while (!atomic_load(&game_over))
        if (rc3ds_pacer_frame(&pacer))
            while (rc3ds_pacer_holding(&pacer) && !atomic_load(&game_over))
                thrd_yield();
    return 0;
}

static rc3ds_pacer_status wait_until_held(void)
{
    rc3ds_pacer_status status;
    do {
        thrd_yield();
        status = rc3ds_pacer_status_now(&pacer);
    } while (!status.held || status.to_run != 0);
    return status;
}

static void steps_ordered_from_another_thread_run_exactly_their_frames(void)
{
    thrd_t game;
    uint32_t wrong = 0;
    rc3ds_pacer_init(&pacer);
    atomic_init(&game_over, false);
    CHECK(thrd_create(&game, play, NULL) == thrd_success);

    rc3ds_pacer_pause(&pacer);
    uint32_t frame = wait_until_held().frame;
    for (uint32_t step = 1; step <= STEPS; step++) {
        uint32_t frames = step % 3 + 1;
        rc3ds_pacer_step(&pacer, frames);
        uint32_t reached = wait_until_held().frame;
        wrong += reached != frame + frames;
        frame = reached;
    }
    atomic_store(&game_over, true);
    thrd_join(game, NULL);

    CHECK(wrong == 0);
}

static void a_game_may_be_put_at_another_frame(void)
{
    rc3ds_pacer_init(&pacer);
    rc3ds_pacer_pause(&pacer);
    CHECK(rc3ds_pacer_frame(&pacer));

    rc3ds_pacer_place(&pacer, 40, 3);

    CHECK(!rc3ds_pacer_status_now(&pacer).held);
    CHECK(frames_until_held(10) == 3);
    rc3ds_pacer_status status = rc3ds_pacer_status_now(&pacer);
    CHECK(status.held && status.frame == 43);
}

static void a_pause_holds_a_game_that_goes_back_meanwhile(void)
{
    rc3ds_pacer_init(&pacer);
    CHECK(!rc3ds_pacer_frame(&pacer));
    rc3ds_pacer_pause(&pacer);

    rc3ds_pacer_place(&pacer, 40, RC3DS_PACER_AS_TOLD);

    CHECK(rc3ds_pacer_frame(&pacer));
    CHECK(rc3ds_pacer_status_now(&pacer).frame == 40);
}

int main(void)
{
    RUN(a_game_runs_freely_at_first);
    RUN(a_pause_holds_at_the_next_frame_until_told_otherwise);
    RUN(a_step_from_a_hold_runs_that_many_frames_and_holds_again);
    RUN(a_game_steps_until_the_last_of_its_frames_starts);
    RUN(a_long_step_ends_only_with_its_last_frames);
    RUN(a_step_while_running_counts_from_the_next_frame);
    RUN(a_step_in_a_hurry_is_one_until_the_next_order);
    RUN(a_new_order_replaces_the_one_before);
    RUN(steps_ordered_from_another_thread_run_exactly_their_frames);
    RUN(a_game_may_be_put_at_another_frame);
    RUN(a_pause_holds_a_game_that_goes_back_meanwhile);
    return check_failures == 0 ? 0 : 1;
}
