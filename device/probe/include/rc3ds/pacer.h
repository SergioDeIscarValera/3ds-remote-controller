#ifndef RC3DS_PACER_H
#define RC3DS_PACER_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define RC3DS_PACER_FREE UINT32_MAX
#define RC3DS_PACER_AS_TOLD (UINT32_MAX - 1u)
#define RC3DS_PACER_SHORT_STEP 60

/* Whether the game runs freely, holds at the start of its next frame, or runs
   a number of frames and then holds. The game's main thread starts frames and
   holds; another thread orders and reads without a lock. */
typedef struct {
    atomic_uint_least32_t to_run;
    atomic_uint_least32_t started;
    atomic_bool held;
    atomic_bool hurries;
} rc3ds_pacer;

typedef struct {
    bool held;
    uint32_t frame;
    uint32_t to_run;
} rc3ds_pacer_status;

void rc3ds_pacer_init(rc3ds_pacer *pacer);

/* A frame starts. True when the game must hold before running it; it then
   calls rc3ds_pacer_holding until that returns false. */
bool rc3ds_pacer_frame(rc3ds_pacer *pacer);

/* True while the game must go on holding; false once it may run the frame. */
bool rc3ds_pacer_holding(rc3ds_pacer *pacer);

void rc3ds_pacer_run(rc3ds_pacer *pacer);
void rc3ds_pacer_pause(rc3ds_pacer *pacer);

/* Runs frames frames from where the game is, then holds; frames is 1 to
   RC3DS_PACER_FREE - 1. */
void rc3ds_pacer_step(rc3ds_pacer *pacer, uint32_t frames);

/* The same for frames that nobody watches on the display, until another order. */
void rc3ds_pacer_hurry(rc3ds_pacer *pacer, uint32_t frames);
bool rc3ds_pacer_hurries(rc3ds_pacer *pacer);

/* True while the game has 1 to RC3DS_PACER_SHORT_STEP of the frames that it was told to run
   still to start. One with more of them runs on, and nobody can wait for its last. */
bool rc3ds_pacer_ends_a_step(rc3ds_pacer *pacer);

/* The number of the next frame to start. */
uint32_t rc3ds_pacer_started(rc3ds_pacer *pacer);

/* Puts the game before the frame that started counts, for one that goes back to it, to
   hold after to_run more or never if that is RC3DS_PACER_FREE. RC3DS_PACER_AS_TOLD leaves
   the order it has, which another thread may be giving now. */
void rc3ds_pacer_place(rc3ds_pacer *pacer, uint32_t started, uint32_t to_run);

/* frame counts the frames that ended before the current one started. */
rc3ds_pacer_status rc3ds_pacer_status_now(rc3ds_pacer *pacer);

#endif
