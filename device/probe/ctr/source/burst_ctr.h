#ifndef RC3DS_BURST_CTR_H
#define RC3DS_BURST_CTR_H

#include "rc3ds/burst.h"
#include "rc3ds/endpoint.h"

/* Takes bursts of what the game presents, on a thread that goes after all of the game's own
   and that is only there meanwhile. hurried_priority is the one it gets when the game leaves
   it too little time. The endpoint tells whether the network is quiet. */
rc3ds_burst_port ctr_burst_port(const rc3ds_endpoint *endpoint, int hurried_priority);

/* The game has just presented a picture on that screen; any thread may tell. */
void ctr_burst_picture_presented(unsigned screen);

/* Ends one that is still under way. */
void ctr_burst_close(void);

#endif
