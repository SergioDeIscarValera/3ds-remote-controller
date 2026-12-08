/* What a game may tell the rc3ds probe. MIT licensed, and complete on its own:
   copy it into the game's tree so the game also builds without the probe.

   probe.mk defines RC3DS_PROBE and puts this directory on the include path.
   Without RC3DS_PROBE every call compiles to nothing.

   Watched values: the host reads each by name, as it was at the start of a
   frame. Watch from the main thread; the variable must outlive the game's loop
   or be watched again at its new place. Names are 1 to 31 letters, digits,
   '_', '.' or '-'; up to 64 values. Text is read up to its NUL, capacity or 64
   bytes. A call the probe cannot honour writes why to stderr. */
#ifndef RC3DS_GAME_H
#define RC3DS_GAME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifdef RC3DS_PROBE

void rc3ds_watch_i32(const char *name, const int32_t *value);
void rc3ds_watch_u32(const char *name, const uint32_t *value);
void rc3ds_watch_float(const char *name, const float *value);
void rc3ds_watch_bool(const char *name, const bool *value);
void rc3ds_watch_text(const char *name, const char *text, size_t capacity);

#else

static inline void rc3ds_watch_i32(const char *name, const int32_t *value)
{
    (void)name;
    (void)value;
}

static inline void rc3ds_watch_u32(const char *name, const uint32_t *value)
{
    (void)name;
    (void)value;
}

static inline void rc3ds_watch_float(const char *name, const float *value)
{
    (void)name;
    (void)value;
}

static inline void rc3ds_watch_bool(const char *name, const bool *value)
{
    (void)name;
    (void)value;
}

static inline void rc3ds_watch_text(const char *name, const char *text, size_t capacity)
{
    (void)name;
    (void)text;
    (void)capacity;
}

#endif

#ifdef __cplusplus
}
#endif

#endif
