#ifndef RC3DS_SIMULATOR_GAME_BURST_H
#define RC3DS_SIMULATOR_GAME_BURST_H

#include "rc3ds/burst.h"
#include "rc3ds/endpoint.h"

/* Bursts of what a simulated game presents, marked with its frames. */
rc3ds_burst_port game_burst_open(const rc3ds_endpoint *endpoint);

/* The game presents a picture; frames is how many it drew. */
void game_burst_presented(uint32_t frames, uint64_t now_us);

#endif
