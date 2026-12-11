#ifndef RC3DS_CTR_PLATFORM_H
#define RC3DS_CTR_PLATFORM_H

#include "rc3ds/ctr_screens.h"
#include "rc3ds/platform.h"

#include <3ds.h>

typedef struct {
    Handle install;
    u64 install_offset;
    bool launch_pending;
    uint64_t launch_title_id;
    rc3ds_screen_copy screens;
} ctr_platform_state;

Result ctr_platform_start(void);
void ctr_platform_stop(void);

rc3ds_platform ctr_platform(ctr_platform_state *state);
#endif
