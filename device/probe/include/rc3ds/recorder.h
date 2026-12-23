#ifndef RC3DS_RECORDER_H
#define RC3DS_RECORDER_H

#include "rc3ds/history.h"
#include "rc3ds/journal.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define RC3DS_RECORDER_MACHINE_SIZE 192u
#define RC3DS_RECORDER_NOWHERE UINT32_MAX

typedef enum {
    RC3DS_RECORDER_OFF,
    RC3DS_RECORDER_RECORDS,
    RC3DS_RECORDER_REPLAYS,
} rc3ds_recorder_mode;

/* What the game does as a frame starts. */
typedef enum {
    RC3DS_RECORDER_GO_ON,
    RC3DS_RECORDER_KEEP,    /* keep this moment, then go on */
    RC3DS_RECORDER_GO_BACK, /* go back to the start of the loop */
} rc3ds_recorder_order;

/* Records a game so that it can go back to an earlier frame and run again from there with
   the time and the input it had. The game's main thread calls everything but the
   questions at the end, which any thread may ask.

   Going back puts the memory as it was and replays what follows. The replay ends where
   the recording does, or when the host takes over, and from then on the game records
   again. A frame is numbered by how many came before it. */
typedef struct {
    rc3ds_history history;
    rc3ds_journal journal;
    uint32_t *words;
    uint32_t word_count;
    uint32_t interval;
    uint32_t frame;
    rc3ds_journal_place frame_place;
    uint32_t ticks;
    uint32_t next_moment;
    uint32_t loop_from;
    uint32_t loop_until;
    const uint8_t *watched;
    uint32_t watched_size;
    uint32_t watched_crc;
    atomic_int mode;
    atomic_bool taken_over;
    atomic_uint_least32_t first;
    atomic_uint_least32_t last;
    atomic_uint_least32_t strayed;
    atomic_uint_least32_t changed;
    atomic_uint_least32_t loops;
    atomic_uint_least32_t moments;
    atomic_uint_least32_t used;
} rc3ds_recorder;

/* A replay up to the start of frame. From there the game runs on, or, when until is not
   RC3DS_RECORDER_NOWHERE, replays from frame up to until, not included, again and again.
   When watched_size is not 0, it starts before frame, to tell what changed meanwhile. */
typedef struct {
    uint32_t frame;
    uint32_t until;
    const uint8_t *watched;
    uint32_t watched_size;
} rc3ds_replay;

/* strayed is the first frame in which a replayed game asked for something else than it did
   as it was recorded, and changed the last that changed what the replay watches; each is
   RC3DS_RECORDER_NOWHERE when there is none. used counts bytes. */
typedef struct {
    rc3ds_recorder_mode mode;
    uint32_t first;
    uint32_t last;
    uint32_t strayed;
    uint32_t changed;
    uint32_t loops;
    uint32_t moments;
    uint32_t used;
} rc3ds_recorder_status;

/* Uses room for the recording, and keeps a moment every interval frames. */
void rc3ds_recorder_start(rc3ds_recorder *recorder, uint8_t *room, uint32_t size,
                          uint32_t interval);
void rc3ds_recorder_stop(rc3ds_recorder *recorder);

/* Forgets the recording and starts another, for a game that starts over. */
void rc3ds_recorder_start_again(rc3ds_recorder *recorder);

rc3ds_recorder_order rc3ds_recorder_frame(rc3ds_recorder *recorder, uint32_t frame);

/* Keeps the moment in which the frame starts, right after rc3ds_recorder_frame. machine is
   what the platform needs, besides the memory, to be there again. False when it does not
   fit. */
bool rc3ds_recorder_keep(rc3ds_recorder *recorder, rc3ds_memory_map memory, rc3ds_memory_map except,
                         const void *machine, uint32_t machine_size);

/* Puts the next moment off until at least so many frames after the last, for a game that
   keeping one holds up. */
void rc3ds_recorder_rest(rc3ds_recorder *recorder, uint32_t frames);

/* Where a replay starts, or NULL when what it needs is not recorded. */
const rc3ds_moment *rc3ds_recorder_aim(rc3ds_recorder *recorder, const rc3ds_replay *wanted);

/* Where the loop starts again. */
const rc3ds_moment *rc3ds_recorder_loop_start(const rc3ds_recorder *recorder);

/* What rc3ds_recorder_keep was given with a moment. */
const void *rc3ds_recorder_machine(const rc3ds_moment *moment);

/* Puts the memory back and replays from there. The caller starts the moment's frame. */
void rc3ds_recorder_go_back(rc3ds_recorder *recorder, const rc3ds_moment *moment,
                            rc3ds_memory_map except);

/* The time that the game is told, which is now unless it replays another. */
uint64_t rc3ds_recorder_tick(rc3ds_recorder *recorder, uint64_t now);

/* True when a replay gives the input, in pad. Otherwise pad is what the game gets, and
   is recorded. */
bool rc3ds_recorder_replays_pad(rc3ds_recorder *recorder, rc3ds_pad *pad);
void rc3ds_recorder_pad(rc3ds_recorder *recorder, const rc3ds_pad *pad);

/* The number of the frame that is being recorded, or RC3DS_RECORDER_NOWHERE. */
uint32_t rc3ds_recorder_records(rc3ds_recorder *recorder);

/* From any thread: what the host does next is no replay. */
void rc3ds_recorder_take_over(rc3ds_recorder *recorder);

rc3ds_recorder_status rc3ds_recorder_status_now(rc3ds_recorder *recorder);

#endif
