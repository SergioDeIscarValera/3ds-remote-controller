#ifndef RC3DS_PATH_H
#define RC3DS_PATH_H

#include "rc3ds/message.h"

#include <stdbool.h>

#define RC3DS_PATH_MAX_LENGTH 255u
#define RC3DS_PATH_CAPACITY (RC3DS_PATH_MAX_LENGTH + 1u)

/* Copies path into out as a NUL-terminated string when it is a valid SD card
   path: absolute, at most RC3DS_PATH_MAX_LENGTH bytes, with no empty, "." or
   ".." component and no NUL, backslash or colon. "/" alone names the root.
   Returns false, leaving out unspecified, for anything else. */
bool rc3ds_path_copy(rc3ds_span path, char out[RC3DS_PATH_CAPACITY]);

#endif
