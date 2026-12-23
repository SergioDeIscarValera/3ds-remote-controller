#ifndef RC3DS_RECORDING_CTR_H
#define RC3DS_RECORDING_CTR_H

#include "rc3ds/input.h"
#include "rc3ds/pacer.h"
#include "rc3ds/recording.h"

#include <stdbool.h>
#include <stdint.h>

rc3ds_recording_port ctr_recording_port(rc3ds_pacer *pacer);

/* On the game's main thread, as frame starts: keeps the moment when one is due, or goes
   back to the start of a loop, which does not return. */
void ctr_recording_frame(uint32_t frame);

/* The number of the frame that ended as this one started, or RC3DS_RECORDER_NOWHERE when it
   was not being recorded. */
uint32_t ctr_recording_ended(void);

/* On the game's main thread: goes where the host asked, which does not return. */
void ctr_recording_go_if_asked(void);
bool ctr_recording_asked_to_go(void);

/* True on the main thread while the game replays frames only to get to a later one, and so
   waits for no display. */
bool ctr_recording_hurries(void);

/* main runs again, so what was recorded is another game's. */
void ctr_recording_start_again(void);

/* Memory of the probe that holds part of the game: new code and variables. */
void ctr_recording_add_memory(void *start, uint32_t size);

/* Writes to the game's memory, now and in what was recorded of it. */
void ctr_recording_write(uint32_t address, const void *source, uint32_t size);

/* No thread keeps or puts back the game's memory in between. */
void ctr_recording_hold_still(void);
void ctr_recording_let_go_on(void);

/* The main thread is in the middle of keeping memory or putting it back, so a crash of it
   leaves no frame to go on from. */
bool ctr_recording_holds_memory(void);

/* What svcGetSystemTick and hidScanInput tell the game, by the recorder. */
uint64_t ctr_recording_tick(uint64_t now);
void ctr_recording_scan(rc3ds_input *input, const rc3ds_pad *real);

#endif
