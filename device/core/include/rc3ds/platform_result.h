#ifndef RC3DS_PLATFORM_RESULT_H
#define RC3DS_PLATFORM_RESULT_H

#include <stdint.h>

#define RC3DS_PLATFORM_OK 0u

/* Zero is success. Any other value is the platform's own code, passed to the host untouched. */
typedef uint32_t rc3ds_platform_result;

#endif
