#ifndef RC3DS_CTR_PLATFORM_H
#define RC3DS_CTR_PLATFORM_H

#include "rc3ds/platform.h"

#include <3ds.h>

typedef struct {
    Handle install;
    u64 install_offset;
    bool launch_pending;
} ctr_platform_state;

Result ctr_platform_start(void);
void ctr_platform_stop(void);

rc3ds_platform ctr_platform(ctr_platform_state *state);
u64 ctr_own_title_id(void);

/* The user name set in System Settings, as UTF-8; returns its length. */
size_t ctr_console_name(uint8_t *out, size_t capacity);

#endif
