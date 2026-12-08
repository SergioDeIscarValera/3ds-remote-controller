#ifndef RC3DS_SIMULATOR_ARGUMENTS_H
#define RC3DS_SIMULATOR_ARGUMENTS_H

#include <stdbool.h>
#include <stdint.h>

/* Reads "[port [state-directory]]"; the port defaults to 0, chosen by the system,
   and the directory to ".". Prints the usage and returns false on anything else. */
bool simulator_arguments(int argc, char **argv, uint16_t *port, const char **directory);

#endif
