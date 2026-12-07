#ifndef RC3DS_METRICS_CTR_H
#define RC3DS_METRICS_CTR_H

#include "rc3ds/metrics.h"

rc3ds_metrics *ctr_metrics(void);

/* Marks a new frame; aptMainLoop calls it on the game's main thread. */
void ctr_metrics_frame(void);

/* aptMainLoop's own wait for the system, on the main thread. */
void ctr_metrics_wait_begin(void);
void ctr_metrics_wait_end(void);

#endif
