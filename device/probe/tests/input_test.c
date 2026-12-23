#include "check.h"
#include "rc3ds/input.h"

#include <string.h>

#define KEY_A 1u
#define KEY_B 2u

typedef struct {
    int locks;
    int unlocks;
} lock_count;

typedef struct {
    uint8_t bytes[RC3DS_INPUT_STEP_SIZE * (RC3DS_INPUT_MAX_STEPS + 1)];
    size_t length;
} encoded_steps;

static void count_lock(void *context)
{
    ((lock_count *)context)->locks++;
}

static void count_unlock(void *context)
{
    ((lock_count *)context)->unlocks++;
}

static void start(rc3ds_input *input, lock_count *locks)
{
    memset(locks, 0, sizeof *locks);
    rc3ds_input_init(input, (rc3ds_lock){count_lock, count_unlock, locks});
}

static void add(encoded_steps *steps, rc3ds_input_step step)
{
    size_t written = 0;
    rc3ds_message_encode(&RC3DS_INPUT_STEP_LAYOUT, &step, steps->bytes + steps->length,
                         sizeof steps->bytes - steps->length, &written);
    steps->length += written;
}

static rc3ds_input_status play(rc3ds_input *input, const encoded_steps *steps)
{
    return rc3ds_input_play(input, (rc3ds_span){steps->bytes, (uint32_t)steps->length});
}

static void scan(rc3ds_input *input, uint32_t real_keys)
{
    rc3ds_pad real = {.held = real_keys, .touch_x = 7, .touch_y = 8, .circle_x = -3, .circle_y = 4};
    rc3ds_input_scan(input, &real);
}

static uint32_t remaining(rc3ds_input *input)
{
    uint32_t frames = 0;
    uint32_t scans = 0;
    rc3ds_input_progress(input, &frames, &scans);
    return frames;
}

static void a_step_encodes_to_its_fixed_size(void)
{
    static encoded_steps steps;
    memset(&steps, 0, sizeof steps);

    add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 1});

    CHECK(steps.length == RC3DS_INPUT_STEP_SIZE);
}

static void real_input_passes_through_with_its_presses_and_releases(void)
{
    static rc3ds_input input;
    lock_count locks;
    start(&input, &locks);

    scan(&input, KEY_A);
    CHECK(rc3ds_input_pad(&input)->held == KEY_A && rc3ds_input_down(&input) == KEY_A);
    CHECK(rc3ds_input_pad(&input)->touch_x == 7 && rc3ds_input_pad(&input)->circle_y == 4);
    scan(&input, KEY_A);
    CHECK(rc3ds_input_down(&input) == 0 && rc3ds_input_up(&input) == 0);
    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->held == 0 && rc3ds_input_up(&input) == KEY_A);
}

static void a_step_holds_its_keys_for_its_frames_then_lets_go(void)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 2});
    CHECK(play(&input, &steps) == RC3DS_INPUT_OK);

    scan(&input, KEY_B);
    CHECK(rc3ds_input_pad(&input)->held == (KEY_A | KEY_B));
    CHECK(rc3ds_input_down(&input) == (KEY_A | KEY_B));
    scan(&input, KEY_B);
    CHECK(rc3ds_input_pad(&input)->held == (KEY_A | KEY_B) && rc3ds_input_down(&input) == 0);
    scan(&input, KEY_B);
    CHECK(rc3ds_input_pad(&input)->held == KEY_B && rc3ds_input_up(&input) == KEY_A);
}

static void steps_play_in_order_and_count_down_from_the_play(void)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    uint32_t frames = 0;
    uint32_t scans = 0;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 2});
    add(&steps, (rc3ds_input_step){.keys = KEY_B, .frames = 1});
    scan(&input, 0);

    play(&input, &steps);
    CHECK(remaining(&input) == 3);
    scan(&input, 0);
    CHECK(remaining(&input) == 2 && rc3ds_input_pad(&input)->held == KEY_A);
    scan(&input, 0);
    CHECK(remaining(&input) == 1 && rc3ds_input_pad(&input)->held == KEY_A);
    scan(&input, 0);
    CHECK(remaining(&input) == 0 && rc3ds_input_pad(&input)->held == KEY_B);
    CHECK(rc3ds_input_up(&input) == KEY_A && rc3ds_input_down(&input) == KEY_B);
    scan(&input, 0);
    rc3ds_input_progress(&input, &frames, &scans);
    CHECK(frames == 0 && scans == 5 && rc3ds_input_pad(&input)->held == 0);
    CHECK(locks.locks == locks.unlocks && locks.locks > 0);
}

static void a_new_play_replaces_the_one_playing_and_no_steps_stops_it(void)
{
    static rc3ds_input input;
    static encoded_steps first;
    static encoded_steps second;
    static encoded_steps none;
    lock_count locks;
    start(&input, &locks);
    memset(&first, 0, sizeof first);
    memset(&second, 0, sizeof second);
    memset(&none, 0, sizeof none);
    add(&first, (rc3ds_input_step){.keys = KEY_A, .frames = 100});
    add(&second, (rc3ds_input_step){.keys = KEY_B, .frames = 100});

    play(&input, &first);
    scan(&input, 0);
    play(&input, &second);
    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->held == KEY_B && remaining(&input) == 99);
    CHECK(play(&input, &none) == RC3DS_INPUT_OK);
    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->held == 0 && rc3ds_input_up(&input) == KEY_B);
    CHECK(remaining(&input) == 0);
}

static void a_touch_step_moves_the_touch_and_others_keep_the_real_one(void)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps,
        (rc3ds_input_step){.keys = RC3DS_KEY_TOUCH, .touch_x = 160, .touch_y = 120, .frames = 1});
    add(&steps, (rc3ds_input_step){.keys = KEY_A, .touch_x = 99, .touch_y = 99, .frames = 1});
    play(&input, &steps);

    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->held == RC3DS_KEY_TOUCH);
    CHECK(rc3ds_input_pad(&input)->touch_x == 160 && rc3ds_input_pad(&input)->touch_y == 120);
    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->touch_x == 7 && rc3ds_input_pad(&input)->touch_y == 8);
}

static uint32_t circle_keys(int32_t x, int32_t y, uint32_t real_keys)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps, (rc3ds_input_step){.circle_x = x, .circle_y = y, .frames = 1});
    play(&input, &steps);
    scan(&input, real_keys);
    return rc3ds_input_pad(&input)->held;
}

static void a_circle_position_sets_the_directions_it_points_to(void)
{
    CHECK(circle_keys(0, 156, 0) == RC3DS_KEY_CPAD_UP);
    CHECK(circle_keys(-156, 0, 0) == RC3DS_KEY_CPAD_LEFT);
    CHECK(circle_keys(30, -30, 0) == (RC3DS_KEY_CPAD_RIGHT | RC3DS_KEY_CPAD_DOWN));
    CHECK(circle_keys(156, 50, 0) == RC3DS_KEY_CPAD_RIGHT);
    CHECK(circle_keys(20, 20, 0) == 0);
    CHECK(circle_keys(40, 0, 0) == 0);
    CHECK(circle_keys(41, 0, 0) == RC3DS_KEY_CPAD_RIGHT);
    CHECK(circle_keys(0, 156, RC3DS_KEY_CPAD_DOWN | KEY_A) == (RC3DS_KEY_CPAD_UP | KEY_A));
}

static void a_circle_position_replaces_the_real_one(void)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps, (rc3ds_input_step){.circle_x = 100000, .circle_y = -100000, .frames = 1});
    play(&input, &steps);

    scan(&input, 0);

    CHECK(rc3ds_input_pad(&input)->circle_x == INT16_MAX);
    CHECK(rc3ds_input_pad(&input)->circle_y == -INT16_MAX);
}

static void held_keys_repeat_after_the_delay_then_at_the_interval(void)
{
    static rc3ds_input input;
    lock_count locks;
    start(&input, &locks);

    scan(&input, KEY_A);
    CHECK(rc3ds_input_take_repeat(&input) == KEY_A);
    CHECK(rc3ds_input_take_repeat(&input) == 0);
    for (int frame = 2; frame < 30; frame++) {
        scan(&input, KEY_A);
        CHECK(rc3ds_input_take_repeat(&input) == 0);
    }
    scan(&input, KEY_A);
    CHECK(rc3ds_input_take_repeat(&input) == KEY_A);
    for (int frame = 31; frame < 45; frame++)
        scan(&input, KEY_A);
    CHECK(rc3ds_input_take_repeat(&input) == 0);
    scan(&input, KEY_A);
    CHECK(rc3ds_input_take_repeat(&input) == KEY_A);
}

static void a_zero_delay_turns_repeating_off(void)
{
    static rc3ds_input input;
    lock_count locks;
    start(&input, &locks);
    rc3ds_input_set_repeat(&input, 0, 15);

    for (int frame = 0; frame < 60; frame++) {
        scan(&input, KEY_A);
        CHECK(rc3ds_input_take_repeat(&input) == 0);
    }
}

static void steps_that_cannot_play_are_refused_and_change_nothing(void)
{
    static rc3ds_input input;
    static encoded_steps steps;
    lock_count locks;
    start(&input, &locks);
    memset(&steps, 0, sizeof steps);
    add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 1});
    add(&steps, (rc3ds_input_step){.keys = KEY_B, .frames = 0});
    CHECK(play(&input, &steps) == RC3DS_INPUT_EMPTY_STEP);

    steps.length = RC3DS_INPUT_STEP_SIZE + 1;
    CHECK(play(&input, &steps) == RC3DS_INPUT_MALFORMED);

    memset(&steps, 0, sizeof steps);
    for (uint32_t index = 0; index <= RC3DS_INPUT_MAX_STEPS; index++)
        add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 1});
    CHECK(play(&input, &steps) == RC3DS_INPUT_TOO_MANY_STEPS);

    scan(&input, 0);
    CHECK(rc3ds_input_pad(&input)->held == 0 && remaining(&input) == 0);
}

static void a_scan_again_gives_its_pad_whatever_is_played(void)
{
    rc3ds_input input;
    lock_count locks;
    encoded_steps steps = {.length = 0};
    const rc3ds_pad recorded = {.held = KEY_B, .circle_x = 9};
    start(&input, &locks);
    add(&steps, (rc3ds_input_step){.keys = KEY_A, .frames = 5});
    play(&input, &steps);

    rc3ds_input_scan_again(&input, &recorded);

    CHECK(rc3ds_input_pad(&input)->held == KEY_B && rc3ds_input_pad(&input)->circle_x == 9);
    CHECK(rc3ds_input_down(&input) == KEY_B);
    CHECK(remaining(&input) == 5);
}

int main(void)
{
    RUN(a_step_encodes_to_its_fixed_size);
    RUN(real_input_passes_through_with_its_presses_and_releases);
    RUN(a_step_holds_its_keys_for_its_frames_then_lets_go);
    RUN(steps_play_in_order_and_count_down_from_the_play);
    RUN(a_new_play_replaces_the_one_playing_and_no_steps_stops_it);
    RUN(a_touch_step_moves_the_touch_and_others_keep_the_real_one);
    RUN(a_circle_position_sets_the_directions_it_points_to);
    RUN(a_circle_position_replaces_the_real_one);
    RUN(held_keys_repeat_after_the_delay_then_at_the_interval);
    RUN(a_zero_delay_turns_repeating_off);
    RUN(a_scan_again_gives_its_pad_whatever_is_played);
    RUN(steps_that_cannot_play_are_refused_and_change_nothing);
    return check_failures == 0 ? 0 : 1;
}
