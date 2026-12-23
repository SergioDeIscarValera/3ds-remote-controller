#ifndef RC3DS_STOPS_CTR_H
#define RC3DS_STOPS_CTR_H

#include "rc3ds/pacer.h"
#include "rc3ds/stops.h"

#include <stdbool.h>

/* ends tells when the game must not wait any longer. */
rc3ds_stops_port ctr_stops_port(rc3ds_pacer *pacer, bool (*ends)(void));

/* From the main thread, as a frame starts. */
void ctr_stops_frame(uint32_t frame);

/* Lets a stopped game go on, and has it stop no more until a host asks again. */
void ctr_stops_host_left(void);

/* Whether the main thread waits in the middle of a frame, at a stop or after a crash. */
bool ctr_main_thread_is_parked(void);

#endif
