#ifndef RC3DS_INPUT_H
#define RC3DS_INPUT_H

#include "rc3ds/message.h"
#include "rc3ds/messages.h"

#include <stdbool.h>
#include <stdint.h>

/* libctru's key bits that the merge itself reads or sets. */
#define RC3DS_KEY_TOUCH (1u << 20)
#define RC3DS_KEY_CPAD_RIGHT (1u << 28)
#define RC3DS_KEY_CPAD_LEFT (1u << 29)
#define RC3DS_KEY_CPAD_UP (1u << 30)
#define RC3DS_KEY_CPAD_DOWN (1u << 31)

#define RC3DS_INPUT_STEP_SIZE 18u
#define RC3DS_INPUT_MAX_STEPS 512u

/* What hidScanInput leaves for the game to read. */
typedef struct {
    uint32_t held;
    uint16_t touch_x;
    uint16_t touch_y;
    int16_t circle_x;
    int16_t circle_y;
} rc3ds_pad;

typedef struct {
    void (*lock)(void *context);
    void (*unlock)(void *context);
    void *context;
} rc3ds_lock;

typedef enum {
    RC3DS_INPUT_OK = 0,
    RC3DS_INPUT_MALFORMED,
    RC3DS_INPUT_TOO_MANY_STEPS,
    RC3DS_INPUT_EMPTY_STEP,
} rc3ds_input_status;

/* What the getters tell the game, and what the next scan starts from. */
typedef struct {
    uint32_t delay;
    uint32_t interval;
    uint32_t countdown;
    uint32_t held_before;
    uint32_t down;
    uint32_t up;
    uint32_t repeat;
    rc3ds_pad pad;
} rc3ds_input_keys;

/* Input played on top of the real one. The host's thread plays a sequence and
   reads its progress; the game's thread scans and reads the result, keeping
   libctru's rules for keys pressed, released and repeated. */
typedef struct {
    rc3ds_lock guard;
    rc3ds_input_step slots[2][RC3DS_INPUT_MAX_STEPS];
    rc3ds_input_step *pending;
    rc3ds_input_step *active;
    uint32_t pending_count;
    uint32_t pending_frames;
    bool has_pending;
    uint32_t active_count;
    uint32_t step;
    uint32_t frames_into_step;
    uint32_t remaining_frames;
    uint32_t scans;
    rc3ds_input_keys keys;
} rc3ds_input;

void rc3ds_input_init(rc3ds_input *input, rc3ds_lock guard);

/* The host's side. steps holds input_step records back to back. */
rc3ds_input_status rc3ds_input_play(rc3ds_input *input, rc3ds_span steps);
void rc3ds_input_progress(rc3ds_input *input, uint32_t *remaining_frames, uint32_t *scans);

/* The game's side, from hidScanInput and the getters. */
void rc3ds_input_scan(rc3ds_input *input, const rc3ds_pad *real);
/* A scan that gives pad itself, whatever the host plays. */
void rc3ds_input_scan_again(rc3ds_input *input, const rc3ds_pad *pad);
void rc3ds_input_set_repeat(rc3ds_input *input, uint32_t delay, uint32_t interval);
const rc3ds_pad *rc3ds_input_pad(const rc3ds_input *input);
uint32_t rc3ds_input_down(const rc3ds_input *input);
uint32_t rc3ds_input_up(const rc3ds_input *input);
uint32_t rc3ds_input_take_repeat(rc3ds_input *input);

#endif
