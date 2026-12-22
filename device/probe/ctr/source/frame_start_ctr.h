#ifndef RC3DS_FRAME_START_CTR_H
#define RC3DS_FRAME_START_CTR_H

#include "rc3ds/live.h"

#include <stdbool.h>

/* The point where the game's main thread last asked for a frame, so a crashed game
   can go back to it. The wrapped aptMainLoop keeps the registers its caller expects
   to find again, then calls ctr_main_loop. */
bool ctr_main_loop(void);

/* Keeps the main thread's stack from that point up; call it from ctr_main_loop. */
void ctr_frame_start_keep_stack(void);

/* Whether there is a frame to go back to. */
bool ctr_frame_start_known(void);

rc3ds_live_frame ctr_frame_start_place(void);

/* Starts the frame again, on the main thread only, from a stack that lies outside
   what ctr_frame_start_keep_stack kept: the exception handler's, or deeper than
   the frame. Calls ctr_main_loop as the game's own call did. */
__attribute__((noreturn)) void ctr_frame_start_again(void);

#endif
