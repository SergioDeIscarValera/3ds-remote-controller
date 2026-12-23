#ifndef RC3DS_STATE_H
#define RC3DS_STATE_H

#include "rc3ds/messages.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_STATE_VALUES 64u
#define RC3DS_STATE_NAME_MAX 31u
#define RC3DS_STATE_TEXT_MAX 64u
#define RC3DS_STATE_COPIES 3u

typedef enum {
    RC3DS_STATE_WATCHED,
    RC3DS_STATE_INVALID,
    RC3DS_STATE_FULL,
} rc3ds_state_result;

typedef struct {
    char name[RC3DS_STATE_NAME_MAX + 1u];
    uint8_t kind;
    const void *source;
    size_t text_capacity;
} rc3ds_state_watch;

/* The watched values as they were at the start of one frame. */
typedef struct {
    uint32_t frame;
    uint32_t count;
    uint8_t kinds[RC3DS_STATE_VALUES];
    uint32_t numbers[RC3DS_STATE_VALUES];
    uint8_t text_lengths[RC3DS_STATE_VALUES];
    uint8_t texts[RC3DS_STATE_VALUES][RC3DS_STATE_TEXT_MAX];
} rc3ds_state_copy;

/* Values of the game the host may read, by name. The game's main thread
   watches them and copies them at the start of each frame; another thread may
   read the latest copy meanwhile without a lock: of three copies, the writer
   never takes the one published nor the one being read. A zeroed state is
   empty, so a game may watch values before anything starts. */
typedef struct {
    rc3ds_state_watch watches[RC3DS_STATE_VALUES];
    uint32_t count;
    uint32_t frames;
    rc3ds_state_copy copies[RC3DS_STATE_COPIES];
    atomic_uint published;
    atomic_uint reading;
} rc3ds_state;

/* Watching a name again points it at the new source. Names are 1 to
   RC3DS_STATE_NAME_MAX letters, digits, '_', '.' or '-'; a name, kind or
   source outside that is invalid. A text source is read up to its first NUL,
   capacity or RC3DS_STATE_TEXT_MAX bytes, as UTF-8 with '?' for what is not. */
rc3ds_state_result rc3ds_state_watch_value(rc3ds_state *state, const char *name, uint8_t kind,
                                           const void *source, size_t text_capacity);

/* A frame starts: every watched value is copied, and the copy is published. */
void rc3ds_state_frame(rc3ds_state *state);

/* Watches nothing again and counts frames from 0, for a game that starts over. */
void rc3ds_state_forget(rc3ds_state *state);

/* The latest copy, empty at frame 0 before the first; false when the writer
   kept it busy. */
bool rc3ds_state_read(rc3ds_state *state, rc3ds_state_copy *out);

const char *rc3ds_state_name(const rc3ds_state *state, uint32_t index);

#endif
