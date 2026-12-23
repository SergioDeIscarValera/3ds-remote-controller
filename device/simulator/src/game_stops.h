#ifndef RC3DS_SIMULATOR_GAME_STOPS_H
#define RC3DS_SIMULATOR_GAME_STOPS_H

#include "rc3ds/stops.h"

/* The simulated game runs no code of its own, so it stops nowhere. */
rc3ds_stops_port game_stops_open(void);

#endif
