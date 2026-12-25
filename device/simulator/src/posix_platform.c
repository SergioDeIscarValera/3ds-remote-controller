#define _POSIX_C_SOURCE 200809L

#include "posix_platform.h"

#include "rc3ds/launch.h"

#include <inttypes.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { PATH_CAPACITY = 512 };

static void path_in(const posix_platform_state *state, const char *name, char *path)
{
    snprintf(path, PATH_CAPACITY, "%s/%s", state->directory, name);
}

static void record(const posix_platform_state *state, const char *format, ...)
{
    char path[PATH_CAPACITY];
    va_list arguments;
    path_in(state, "events.log", path);

    FILE *log = fopen(path, "a");
    if (log == NULL)
        return;
    va_start(arguments, format);
    vfprintf(log, format, arguments);
    va_end(arguments);
    fputc('\n', log);
    fclose(log);
}

static uint32_t now_ms(void *context)
{
    struct timespec now;
    (void)context;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint32_t)(now.tv_sec * 1000 + now.tv_nsec / 1000000);
}

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    (void)context;
    FILE *source = fopen("/dev/urandom", "rb");
    if (source == NULL || fread(out, 1, size, source) != size)
        abort();
    fclose(source);
}

static rc3ds_platform_result device_info(void *context, rc3ds_device_info *info)
{
    (void)context;
    info->model = 1;
    info->battery_percent = 77;
    info->wifi_strength = 3;
    info->luma_version = 0x0D040000;
    info->sd_free_bytes = UINT64_C(1) << 32;
    info->sd_total_bytes = UINT64_C(1) << 33;
    strcpy(info->system_version, "simulator");
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result install_begin(void *context)
{
    posix_platform_state *state = context;
    char path[PATH_CAPACITY];

    path_in(state, "refuse-install", path);
    if (access(path, F_OK) == 0)
        return POSIX_PLATFORM_REFUSAL;

    path_in(state, "install.partial", path);
    state->install = fopen(path, "wb");
    state->install_size = 0;
    return state->install != NULL ? RC3DS_PLATFORM_OK : POSIX_PLATFORM_REFUSAL;
}

static rc3ds_platform_result install_write(void *context, const uint8_t *data, size_t size)
{
    posix_platform_state *state = context;
    if (fwrite(data, 1, size, state->install) != size)
        return POSIX_PLATFORM_REFUSAL;
    state->install_size += size;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result install_finish(void *context)
{
    posix_platform_state *state = context;
    char partial[PATH_CAPACITY];
    char installed[PATH_CAPACITY];

    path_in(state, "install.partial", partial);
    path_in(state, "installed.cia", installed);
    if (fclose(state->install) != 0 || rename(partial, installed) != 0)
        return POSIX_PLATFORM_REFUSAL;
    state->install = NULL;
    record(state, "install %zu", state->install_size);
    return RC3DS_PLATFORM_OK;
}

static void install_abort(void *context)
{
    posix_platform_state *state = context;
    char path[PATH_CAPACITY];

    if (state->install != NULL)
        fclose(state->install);
    state->install = NULL;
    path_in(state, "install.partial", path);
    remove(path);
    record(state, "abort");
}

static rc3ds_platform_result title_delete(void *context, uint64_t title_id)
{
    if (title_id == 0)
        return POSIX_PLATFORM_REFUSAL;
    record(context, "delete %016" PRIx64, title_id);
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result title_launch(void *context, uint64_t title_id, uint8_t flags)
{
    bool paused = (flags & RC3DS_LAUNCH_PAUSED) != 0;
    if (title_id == 0) /* as the console refuses one that is not installed */
        return POSIX_PLATFORM_REFUSAL;
    posix_platform_state *state = context;
    record(state, "launch %016" PRIx64 "%s", title_id, paused ? " paused" : "");
    state->launched = title_id;
    return RC3DS_PLATFORM_OK;
}

static uint32_t show_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    posix_platform_state *state = context;
    return agent_screens_show(state->screens, read, reader);
}

rc3ds_platform posix_platform(posix_platform_state *state)
{
    return (rc3ds_platform){
        .context = state,
        .now_ms = now_ms,
        .random = random_bytes,
        .device_info = device_info,
        .install_begin = install_begin,
        .install_write = install_write,
        .install_finish = install_finish,
        .install_abort = install_abort,
        .title_delete = title_delete,
        .title_launch = title_launch,
        .show_screens = show_screens,
    };
}
