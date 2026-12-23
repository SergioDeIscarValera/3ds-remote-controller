#ifndef RC3DS_SIMULATOR_GAME_RECORDING_H
#define RC3DS_SIMULATOR_GAME_RECORDING_H

#include "rc3ds/crash.h"
#include "rc3ds/history.h"
#include "rc3ds/input.h"
#include "rc3ds/live.h"
#include "rc3ds/pacer.h"
#include "rc3ds/recording.h"

#include <stdbool.h>

/* What the simulated game is made of. live finds where the host's addresses lie. */
typedef struct {
    rc3ds_memory_map memory;
    const rc3ds_live_port *live;
    rc3ds_input *input;
    rc3ds_pacer *pacer;
    rc3ds_crash *crash;
} recorded_game;

/* Records the simulated game with the recorder of the console's. The memory ranges may
   come in any order. */
rc3ds_recording_port game_recording_open(const recorded_game *game);

bool game_recording_started(void);

/* The number of the frame that is being recorded, or RC3DS_RECORDER_NOWHERE. */
uint32_t game_recording_records(void);

/* A frame starts. */
void game_recording_frame(void);

/* Whether the game went to another frame since the last call. */
bool game_recording_went(void);

/* The game reads its input. */
void game_recording_scan(const rc3ds_pad *real);

/* Writes to the game's memory, now and in what was recorded of it. */
void game_recording_write(uint8_t *target, const uint8_t *source, uint32_t size);

/* The game starts over. */
void game_recording_start_again(void);

#endif
