#ifndef RC3DS_METRICS_CTR_H
#define RC3DS_METRICS_CTR_H

#include "rc3ds/metrics.h"

rc3ds_metrics *ctr_metrics(void);

/* Reads the heap, linear memory and VRAM from libctru's allocators. */
void ctr_memory_status(void *context, rc3ds_memory_status_response *out);

/* Marks a new frame; aptMainLoop calls it on the game's main thread. The first
   call turns on the GPU's performance log, which then times every frame. The
   frame that ends is the recording's number, or RC3DS_METRICS_NAMELESS. */
void ctr_metrics_frame(uint32_t number);

/* The frame now starting is held for stepping. */
void ctr_metrics_held(void);

/* Waits until the GPU has done what the game gave citro3d to draw. */
void ctr_metrics_wait_for_the_gpu(void);

/* citro3d waited for the display as it synchronized a frame, on any thread. */
void ctr_metrics_citro3d_waited(void);

/* aptMainLoop's own wait for the system, on the main thread. */
void ctr_metrics_wait_begin(void);
void ctr_metrics_wait_end(void);

#endif
