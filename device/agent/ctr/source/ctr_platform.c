#include "ctr_platform.h"

#include <string.h>

#define LUMA_VERSION_INFO_TYPE 0x10000
#define DELIVER_ARGUMENT_SIZE 0x300
#define DELIVER_MAGIC 0x44334352u
#define USER_NAME_BLOCK 0x000A0000
#define USER_NAME_BLOCK_SIZE 0x1C
#define USER_NAME_UNITS 10

typedef struct {
    u32 magic;
    u64 return_title_id;
} __attribute__((packed)) deliver_argument;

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
    return result;
}

void ctr_platform_stop(void)
{
    mcuHwcExit();
    ptmuExit();
    amExit();
    cfguExit();
}

u64 ctr_own_title_id(void)
{
    u64 title_id = 0;
    APT_GetProgramID(&title_id);
    return title_id;
}

size_t ctr_console_name(uint8_t *out, size_t capacity)
{
    u16 block[USER_NAME_BLOCK_SIZE / sizeof(u16)] = {0};
    ssize_t written;

    if (R_FAILED(CFGU_GetConfigInfoBlk2(sizeof block, USER_NAME_BLOCK, block)))
        return 0;
    block[USER_NAME_UNITS] = 0;
    written = utf16_to_utf8(out, block, capacity);
    if (written < 0)
        return 0;
    return (size_t)written < capacity ? (size_t)written : capacity;
}

static uint32_t now_ms(void *context)
{
    (void)context;
    return (uint32_t)osGetTime();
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

static rc3ds_platform_result title_launch(void *context, uint64_t title_id)
{
    ctr_platform_state *state = context;
    deliver_argument argument = {DELIVER_MAGIC, ctr_own_title_id()};

    memset(deliver_buffer, 0, sizeof deliver_buffer);
    memcpy(deliver_buffer, &argument, sizeof argument);
    aptSetChainloader(title_id, MEDIATYPE_SD);
    aptSetChainloaderArgs(deliver_buffer, sizeof deliver_buffer, NULL);
    state->launch_pending = true;
    return RC3DS_PLATFORM_OK;
}

rc3ds_platform ctr_platform(ctr_platform_state *state)
{
    return (rc3ds_platform){
        .context = state,
        .now_ms = now_ms,
        .device_info = device_info,
        .install_begin = install_begin,
        .install_write = install_write,
        .install_finish = install_finish,
        .install_abort = install_abort,
        .title_delete = title_delete,
        .title_launch = title_launch,
    };
}
