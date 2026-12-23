#ifndef RC3DS_FRAME_START_CTR_H
#define RC3DS_FRAME_START_CTR_H

#include "rc3ds/live.h"

#include <stdbool.h>

#define CTR_FRAME_REGISTERS_SIZE 112u

/* The point where the game's main thread last asked for a frame, so a crashed game
   can go back to it. The wrapped aptMainLoop keeps the registers its caller expects
   to find again, then calls ctr_main_loop. */
bool ctr_main_loop(void);

/* Keeps the main thread's stack from that point up; call it from ctr_main_loop. */
void ctr_frame_start_keep_stack(void);

/* Whether there is a frame to go back to. */
bool ctr_frame_start_known(void);

/* The main loop is over, and none has started since. */
void ctr_frame_start_forget(void);

rc3ds_live_frame ctr_frame_start_place(void);

/* The registers as the frame starts, which a recording keeps with the memory. */
void ctr_frame_start_get_registers(void *registers);
void ctr_frame_start_set_registers(const void *registers);

/* Starts the frame whose registers were set, with the stack as it is now. The caller
   stands on another one. */
__attribute__((noreturn)) void ctr_frame_start_go(void);

/* Starts the frame again, on the main thread only, from a stack that lies outside
   what ctr_frame_start_keep_stack kept: the exception handler's, or deeper than
   the frame. Calls ctr_main_loop as the game's own call did. */
__attribute__((noreturn)) void ctr_frame_start_again(void);

#endif
