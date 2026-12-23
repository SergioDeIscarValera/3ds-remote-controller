#ifndef RC3DS_SOCKETS_CTR_H
#define RC3DS_SOCKETS_CTR_H

#include <stdbool.h>

/* Gives the probe's sockets handles of their own. libctru keeps handles in the game's heap
   and in a table of the game's files, and both go back in time with the game. */

/* The calling thread's sockets are the probe's, until it says otherwise. */
void ctr_sockets_are_the_probes(bool probes);

#endif
