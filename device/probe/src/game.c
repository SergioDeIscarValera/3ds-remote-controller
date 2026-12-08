/* The calls of rc3ds_game.h, on the one state the probe of this game serves. */
#ifndef RC3DS_PROBE
#define RC3DS_PROBE 1
#endif
#include "rc3ds_game.h"

#include "rc3ds/game_state.h"

#include <stdio.h>

static rc3ds_state state;

rc3ds_state *rc3ds_game_state(void)
{
    return &state;
}

static void watch(const char *name, uint8_t kind, const void *source, size_t text_capacity)
{
    switch (rc3ds_state_watch_value(&state, name, kind, source, text_capacity)) {
    case RC3DS_STATE_WATCHED:
        return;
    case RC3DS_STATE_INVALID:
        fprintf(stderr,
                "rc3ds: cannot watch \"%s\": a name is 1 to %u letters, digits, '_', '.' "
                "or '-', and the value must exist\n",
                name == NULL ? "" : name, RC3DS_STATE_NAME_MAX);
        return;
    case RC3DS_STATE_FULL:
        fprintf(stderr, "rc3ds: cannot watch \"%s\": %u values are watched already\n", name,
                RC3DS_STATE_VALUES);
        return;
    }
}

void rc3ds_watch_i32(const char *name, const int32_t *value)
{
    watch(name, RC3DS_STATE_KIND_I32, value, 0);
}

void rc3ds_watch_u32(const char *name, const uint32_t *value)
{
    watch(name, RC3DS_STATE_KIND_U32, value, 0);
}

void rc3ds_watch_float(const char *name, const float *value)
{
    watch(name, RC3DS_STATE_KIND_F32, value, 0);
}

void rc3ds_watch_bool(const char *name, const bool *value)
{
    watch(name, RC3DS_STATE_KIND_BOOL, value, 0);
}

void rc3ds_watch_text(const char *name, const char *text, size_t capacity)
{
    watch(name, RC3DS_STATE_KIND_TEXT, text, capacity);
}
