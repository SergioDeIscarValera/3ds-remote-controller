#ifndef RC3DS_PLATFORM_H
#define RC3DS_PLATFORM_H

#include "rc3ds/screens.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_PLATFORM_OK 0u
#define RC3DS_SYSTEM_VERSION_CAPACITY 32

/* Zero is success. Any other value is the platform's own code, passed to the host untouched. */
typedef uint32_t rc3ds_platform_result;

typedef struct {
    uint8_t model;
    uint8_t is_new_3ds;
    uint8_t battery_percent;
    uint8_t is_charging;
    uint8_t wifi_strength;
    uint32_t luma_version;
    uint64_t sd_free_bytes;
    uint64_t sd_total_bytes;
    char system_version[RC3DS_SYSTEM_VERSION_CAPACITY];
} rc3ds_device_info;

typedef struct {
    void *context;
    uint32_t (*now_ms)(void *context);
    /* Fills out with bytes good enough for keys. */
    void (*random)(void *context, uint8_t *out, size_t size);
    rc3ds_platform_result (*device_info)(void *context, rc3ds_device_info *info);
    rc3ds_platform_result (*install_begin)(void *context);
    rc3ds_platform_result (*install_write)(void *context, const uint8_t *data, size_t size);
    rc3ds_platform_result (*install_finish)(void *context);
    void (*install_abort)(void *context);
    rc3ds_platform_result (*title_delete)(void *context, uint64_t title_id);
    /* Arranges the jump. It happens when the application leaves its main loop. flags are
       those of rc3ds/launch.h: a paused title that links the probe holds at the start of
       its first frame. */
    rc3ds_platform_result (*title_launch)(void *context, uint64_t title_id, uint8_t flags);
    /* Shows both screens as they are now, as a screen source does. */
    uint32_t (*show_screens)(void *context, rc3ds_screens_reader read, void *reader);
} rc3ds_platform;

#endif
