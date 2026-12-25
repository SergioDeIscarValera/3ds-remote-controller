#include "ctr_platform.h"

#include "rc3ds/ctr_console.h"
#include "rc3ds/launch.h"

#include <stdlib.h>
#include <string.h>

#define LUMA_VERSION_INFO_TYPE 0x10000
#define DELIVER_ARGUMENT_SIZE 0x300

static u8 deliver_buffer[DELIVER_ARGUMENT_SIZE];

Result ctr_platform_start(void)
{
    Result result = cfguInit();
    if (R_SUCCEEDED(result))
        result = amInit();
    if (R_SUCCEEDED(result))
        result = ptmuInit();
    if (R_SUCCEEDED(result))
        result = mcuHwcInit();
    if (R_SUCCEEDED(result))
        result = psInit();
    return result;
}

void ctr_platform_stop(void)
{
    psExit();
    mcuHwcExit();
    ptmuExit();
    amExit();
    cfguExit();
}

static uint32_t now_ms(void *context)
{
    (void)context;
    return (uint32_t)osGetTime();
}

static void random_bytes(void *context, uint8_t *out, size_t size)
{
    (void)context;
    if (R_FAILED(PS_GenerateRandomBytes(out, size)))
        svcBreak(USERBREAK_PANIC);
}

static rc3ds_platform_result device_info(void *context, rc3ds_device_info *info)
{
    FS_ArchiveResource sd = {0};
    bool is_new_3ds = false;
    s64 luma_version = 0;
    (void)context;

    Result result = CFGU_GetSystemModel(&info->model);
    if (R_SUCCEEDED(result))
        result = FSUSER_GetArchiveResource(&sd, SYSTEM_MEDIATYPE_SD);
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;

    APT_CheckNew3DS(&is_new_3ds);
    MCUHWC_GetBatteryLevel(&info->battery_percent);
    PTMU_GetBatteryChargeState(&info->is_charging);
    svcGetSystemInfo(&luma_version, LUMA_VERSION_INFO_TYPE, 0);
    osGetSystemVersionDataString(NULL, NULL, info->system_version, RC3DS_SYSTEM_VERSION_CAPACITY);

    info->is_new_3ds = is_new_3ds;
    info->wifi_strength = osGetWifiStrength();
    info->luma_version = (u32)luma_version;
    info->sd_free_bytes = (u64)sd.freeClusters * sd.clusterSize;
    info->sd_total_bytes = (u64)sd.totalClusters * sd.clusterSize;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result install_begin(void *context)
{
    ctr_platform_state *state = context;
    state->install_offset = 0;
    return (rc3ds_platform_result)AM_StartCiaInstallOverwrite(&state->install, MEDIATYPE_SD);
}

static rc3ds_platform_result install_write(void *context, const uint8_t *data, size_t size)
{
    ctr_platform_state *state = context;
    u32 written = 0;
    Result result = FSFILE_Write(state->install, &written, state->install_offset, data, size, 0);
    state->install_offset += size;
    return (rc3ds_platform_result)result;
}

static rc3ds_platform_result install_finish(void *context)
{
    ctr_platform_state *state = context;
    return (rc3ds_platform_result)AM_FinishCiaInstall(state->install);
}

static void install_abort(void *context)
{
    ctr_platform_state *state = context;
    AM_CancelCIAInstall(state->install);
}

static rc3ds_platform_result title_delete(void *context, uint64_t title_id)
{
    (void)context;
    return (rc3ds_platform_result)AM_DeleteTitle(MEDIATYPE_SD, title_id);
}

static rc3ds_platform_result title_launch(void *context, uint64_t title_id, uint8_t flags)
{
    ctr_platform_state *state = context;
    AM_TitleEntry installed;
    Result found = AM_GetTitleInfo(MEDIATYPE_SD, 1, &title_id, &installed);
    if (R_FAILED(found))
        return (rc3ds_platform_result)found;
    memset(deliver_buffer, 0, sizeof deliver_buffer);
    rc3ds_launch_argument_write(rc3ds_own_title_id(), flags, deliver_buffer);
    aptSetChainloader(title_id, MEDIATYPE_SD);
    aptSetChainloaderArgs(deliver_buffer, sizeof deliver_buffer, NULL);
    state->launch_pending = true;
    state->launch_title_id = title_id;
    return RC3DS_PLATFORM_OK;
}

/* The agent serves requests between its frames, so the screens it reads are whole. */
static uint32_t show_screens(void *context, rc3ds_screens_reader read, void *reader)
{
    (void)context;
    return rc3ds_show_screens(read, reader, true);
}

rc3ds_platform ctr_platform(ctr_platform_state *state)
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
