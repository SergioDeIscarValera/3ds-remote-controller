#ifndef RC3DS_TRACE_CTR_H
#define RC3DS_TRACE_CTR_H

#include "rc3ds/profile.h"

rc3ds_profile_port ctr_profile_port(void);

/* On the game's main thread, as its main loop asks for a frame and as it gets it. */
void ctr_trace_frame_ends(void);
void ctr_trace_frame_starts(void);

/* On the same thread, as it waits and goes on. */
void ctr_trace_wait_begins(void);
void ctr_trace_wait_ends(void);

#endif
