#include "rc3ds/input.h"

#include <string.h>

#define DEFAULT_REPEAT_DELAY 30u
#define DEFAULT_REPEAT_INTERVAL 15u
#define DIRECTION_RADIUS 40
#define CPAD_KEYS                                                                                  \
    (RC3DS_KEY_CPAD_RIGHT | RC3DS_KEY_CPAD_LEFT | RC3DS_KEY_CPAD_UP | RC3DS_KEY_CPAD_DOWN)

void rc3ds_input_init(rc3ds_input *input, rc3ds_lock guard)
{
    memset(input, 0, sizeof *input);
    input->guard = guard;
    input->pending = input->slots[0];
    input->active = input->slots[1];
    input->keys.delay = DEFAULT_REPEAT_DELAY;
    input->keys.interval = DEFAULT_REPEAT_INTERVAL;
    input->keys.countdown = DEFAULT_REPEAT_DELAY;
}

static void lock(const rc3ds_input *input)
{
    if (input->guard.lock != NULL)
        input->guard.lock(input->guard.context);
}

static void unlock(const rc3ds_input *input)
{
    if (input->guard.unlock != NULL)
        input->guard.unlock(input->guard.context);
}

static bool decode_step(rc3ds_span steps, uint32_t index, rc3ds_input_step *out)
{
    return rc3ds_message_decode(&RC3DS_INPUT_STEP_LAYOUT,
                                steps.data + (size_t)index * RC3DS_INPUT_STEP_SIZE,
                                RC3DS_INPUT_STEP_SIZE, out) == RC3DS_MESSAGE_OK;
}

static rc3ds_input_status check(rc3ds_span steps, uint32_t *count)
{
    rc3ds_input_step step;

    if (steps.length % RC3DS_INPUT_STEP_SIZE != 0)
        return RC3DS_INPUT_MALFORMED;
    *count = steps.length / RC3DS_INPUT_STEP_SIZE;
    if (*count > RC3DS_INPUT_MAX_STEPS)
        return RC3DS_INPUT_TOO_MANY_STEPS;
    for (uint32_t index = 0; index < *count; index++) {
        if (!decode_step(steps, index, &step))
            return RC3DS_INPUT_MALFORMED;
        if (step.frames == 0)
            return RC3DS_INPUT_EMPTY_STEP;
    }
    return RC3DS_INPUT_OK;
}

rc3ds_input_status rc3ds_input_play(rc3ds_input *input, rc3ds_span steps)
{
    uint32_t count = 0;
    rc3ds_input_status status = check(steps, &count);
    if (status != RC3DS_INPUT_OK)
        return status;

    lock(input);
    input->pending_frames = 0;
    for (uint32_t index = 0; index < count; index++) {
        decode_step(steps, index, &input->pending[index]);
        input->pending_frames += input->pending[index].frames;
    }
    input->pending_count = count;
    input->has_pending = true;
    unlock(input);
    return RC3DS_INPUT_OK;
}

void rc3ds_input_progress(rc3ds_input *input, uint32_t *remaining_frames, uint32_t *scans)
{
    lock(input);
    *remaining_frames = input->has_pending ? input->pending_frames : input->remaining_frames;
    *scans = input->scans;
    unlock(input);
}

/* Takes a sequence the host played since the last scan, and counts this scan. */
static const rc3ds_input_step *next_step(rc3ds_input *input)
{
    lock(input);
    if (input->has_pending) {
        rc3ds_input_step *taken = input->pending;
        input->pending = input->active;
        input->active = taken;
        input->active_count = input->pending_count;
        input->remaining_frames = input->pending_frames;
        input->step = 0;
        input->frames_into_step = 0;
        input->has_pending = false;
    }
    const rc3ds_input_step *current =
        input->step < input->active_count ? &input->active[input->step] : NULL;
    if (current != NULL) {
        input->remaining_frames--;
        if (++input->frames_into_step == current->frames) {
            input->step++;
            input->frames_into_step = 0;
        }
    }
    input->scans++;
    unlock(input);
    return current;
}

static int16_t clamp_axis(int32_t value)
{
    if (value > INT16_MAX)
        return INT16_MAX;
    if (value < -INT16_MAX)
        return -INT16_MAX;
    return (int16_t)value;
}

/* The directions the system reports for a circle pad position: none within a
   radius of 40, then sectors of 30 and 60 degrees around each axis. */
static uint32_t directions_of(int32_t x, int32_t y)
{
    int64_t across = (int64_t)x * x;
    int64_t along = (int64_t)y * y;
    uint32_t keys = 0;

    if (across + along <= (int64_t)DIRECTION_RADIUS * DIRECTION_RADIUS)
        return 0;
    if (x != 0 && along < 3 * across)
        keys |= x > 0 ? RC3DS_KEY_CPAD_RIGHT : RC3DS_KEY_CPAD_LEFT;
    if (x == 0 || 3 * along > across)
        keys |= y > 0 ? RC3DS_KEY_CPAD_UP : RC3DS_KEY_CPAD_DOWN;
    return keys;
}

static rc3ds_pad merge(const rc3ds_pad *real, const rc3ds_input_step *step)
{
    rc3ds_pad pad = *real;
    if (step == NULL)
        return pad;
    pad.held |= step->keys;
    if ((step->keys & RC3DS_KEY_TOUCH) != 0) {
        pad.touch_x = step->touch_x;
        pad.touch_y = step->touch_y;
    }
    if (step->circle_x != 0 || step->circle_y != 0) {
        pad.circle_x = clamp_axis(step->circle_x);
        pad.circle_y = clamp_axis(step->circle_y);
        pad.held =
            (real->held & ~CPAD_KEYS) | step->keys | directions_of(step->circle_x, step->circle_y);
    }
    return pad;
}

/* The same rules as libctru's hidScanInput, applied to the merged keys. */
static void update_keys(rc3ds_input_keys *keys)
{
    uint32_t held = keys->pad.held;
    uint32_t before = keys->held_before;

    keys->down = ~before & held;
    keys->up = before & ~held;
    if (keys->delay != 0) {
        if (held != before) {
            keys->countdown = keys->delay;
            keys->repeat = keys->down;
        }
        if (--keys->countdown == 0) {
            keys->countdown = keys->interval;
            keys->repeat = held;
        }
    }
    keys->held_before = held;
}

void rc3ds_input_scan(rc3ds_input *input, const rc3ds_pad *real)
{
    input->keys.pad = merge(real, next_step(input));
    update_keys(&input->keys);
}

void rc3ds_input_scan_again(rc3ds_input *input, const rc3ds_pad *pad)
{
    input->keys.pad = *pad;
    update_keys(&input->keys);
}

void rc3ds_input_set_repeat(rc3ds_input *input, uint32_t delay, uint32_t interval)
{
    input->keys.delay = delay;
    input->keys.interval = interval;
    input->keys.countdown = delay;
}

const rc3ds_pad *rc3ds_input_pad(const rc3ds_input *input)
{
    return &input->keys.pad;
}

uint32_t rc3ds_input_down(const rc3ds_input *input)
{
    return input->keys.down;
}

uint32_t rc3ds_input_up(const rc3ds_input *input)
{
    return input->keys.up;
}

uint32_t rc3ds_input_take_repeat(rc3ds_input *input)
{
    uint32_t repeat = input->keys.repeat;
    input->keys.repeat = 0;
    return repeat;
}
