#include "rc3ds/agent.h"

#include "rc3ds/launch.h"
#include "rc3ds/messages.h"

#include <stdlib.h>
#include <string.h>

static void abandon_install(rc3ds_agent *agent)
{
    if (!agent->install.active)
        return;
    agent->platform->install_abort(agent->platform->context);
    agent->install.active = false;
}

static bool require_install(const rc3ds_agent *agent, const rc3ds_request *request)
{
    if (agent->install.active)
        return true;
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no install in progress");
    return false;
}

static void handle_device_info(void *context, const rc3ds_request *request)
{
    const rc3ds_platform *platform = ((rc3ds_agent *)context)->platform;
    rc3ds_device_info info;
    memset(&info, 0, sizeof info);

    if (!rc3ds_request_decode(request, &RC3DS_DEVICE_INFO_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_platform_result result = platform->device_info(platform->context, &info);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(request, result, "could not read the device state");
        return;
    }

    info.system_version[RC3DS_SYSTEM_VERSION_CAPACITY - 1] = '\0';
    rc3ds_device_info_response response = {
        .model = info.model,
        .is_new_3ds = info.is_new_3ds,
        .battery_percent = info.battery_percent,
        .is_charging = info.is_charging,
        .wifi_strength = info.wifi_strength,
        .luma_version = info.luma_version,
        .sd_free_bytes = info.sd_free_bytes,
        .sd_total_bytes = info.sd_total_bytes,
        .system_version = {(const uint8_t *)info.system_version,
                           (uint32_t)strlen(info.system_version)},
    };
    rc3ds_request_reply(request, &RC3DS_DEVICE_INFO_RESPONSE_LAYOUT, &response);
}

static void handle_install_begin(void *context, const rc3ds_request *request)
{
    rc3ds_agent *agent = context;
    const rc3ds_platform *platform = agent->platform;
    rc3ds_install_begin_request begin;

    if (!rc3ds_request_decode(request, &RC3DS_INSTALL_BEGIN_REQUEST_LAYOUT, &begin))
        return;
    if (agent->install.active) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "an install is in progress");
        return;
    }
    if (begin.size == 0) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "nothing to install");
        return;
    }
    rc3ds_platform_result result = platform->install_begin(platform->context);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(request, result, "could not start the install");
        return;
    }

    agent->install = (rc3ds_install){
        .active = true,
        .announced_size = begin.size,
        .title_id = begin.title_id,
        .started_ms = platform->now_ms(platform->context),
    };
    rc3ds_request_reply(request, &RC3DS_INSTALL_BEGIN_RESPONSE_LAYOUT, NULL);
}

static void handle_install_chunk(void *context, const rc3ds_request *request)
{
    rc3ds_agent *agent = context;
    const rc3ds_platform *platform = agent->platform;
    rc3ds_install_chunk_request chunk;

    if (!rc3ds_request_decode(request, &RC3DS_INSTALL_CHUNK_REQUEST_LAYOUT, &chunk) ||
        !require_install(agent, request))
        return;
    if (chunk.data.length > agent->install.announced_size - agent->install.received) {
        abandon_install(agent);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "more data than announced");
        return;
    }
    rc3ds_platform_result result =
        platform->install_write(platform->context, chunk.data.data, chunk.data.length);
    if (result != RC3DS_PLATFORM_OK) {
        abandon_install(agent);
        rc3ds_request_fail_platform(request, result, "could not write the title");
        return;
    }

    agent->install.received += chunk.data.length;
    rc3ds_install_chunk_response response = {.received = agent->install.received};
    rc3ds_request_reply(request, &RC3DS_INSTALL_CHUNK_RESPONSE_LAYOUT, &response);
}

/* The new build takes over once this reply is out, as a launch of any other title would. */
static bool relaunch_after_updating_itself(rc3ds_agent *agent)
{
    const rc3ds_platform *platform = agent->platform;
    agent->updating = agent->install.title_id == agent->own_title_id &&
                      platform->title_launch(platform->context, agent->own_title_id,
                                             RC3DS_LAUNCH_UPDATED) == RC3DS_PLATFORM_OK;
    return agent->updating;
}

static void handle_install_finish(void *context, const rc3ds_request *request)
{
    rc3ds_agent *agent = context;
    const rc3ds_platform *platform = agent->platform;

    if (!rc3ds_request_decode(request, &RC3DS_INSTALL_FINISH_REQUEST_LAYOUT, NULL) ||
        !require_install(agent, request))
        return;
    if (agent->install.received != agent->install.announced_size) {
        abandon_install(agent);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "less data than announced");
        return;
    }

    uint32_t written_at = platform->now_ms(platform->context);
    rc3ds_platform_result result = platform->install_finish(platform->context);
    if (result != RC3DS_PLATFORM_OK) {
        abandon_install(agent);
        rc3ds_request_fail_platform(request, result, "could not finish the install");
        return;
    }

    agent->install.active = false;
    rc3ds_install_finish_response response = {
        .write_ms = written_at - agent->install.started_ms,
        .finish_ms = platform->now_ms(platform->context) - written_at,
        .relaunching = relaunch_after_updating_itself(agent),
    };
    rc3ds_request_reply(request, &RC3DS_INSTALL_FINISH_RESPONSE_LAYOUT, &response);
}

static void handle_install_abort(void *context, const rc3ds_request *request)
{
    if (!rc3ds_request_decode(request, &RC3DS_INSTALL_ABORT_REQUEST_LAYOUT, NULL))
        return;
    abandon_install(context);
    rc3ds_request_reply(request, &RC3DS_INSTALL_ABORT_RESPONSE_LAYOUT, NULL);
}

static void handle_title_launch(void *context, const rc3ds_request *request)
{
    const rc3ds_agent *agent = context;
    const rc3ds_platform *platform = agent->platform;
    rc3ds_title_launch_request launch;

    if (!rc3ds_request_decode(request, &RC3DS_TITLE_LAUNCH_REQUEST_LAYOUT, &launch))
        return;
    if (agent->install.active) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "an install is in progress");
        return;
    }
    rc3ds_platform_result result = platform->title_launch(
        platform->context, launch.title_id, launch.paused != 0 ? RC3DS_LAUNCH_PAUSED : 0);
    if (result != RC3DS_PLATFORM_OK)
        rc3ds_request_fail_platform(request, result,
                                    "could not launch the title: is it installed?");
    else
        rc3ds_request_reply(request, &RC3DS_TITLE_LAUNCH_RESPONSE_LAYOUT, NULL);
}

static void handle_title_delete(void *context, const rc3ds_request *request)
{
    const rc3ds_platform *platform = ((rc3ds_agent *)context)->platform;
    rc3ds_title_delete_request deletion;

    if (!rc3ds_request_decode(request, &RC3DS_TITLE_DELETE_REQUEST_LAYOUT, &deletion))
        return;
    rc3ds_platform_result result = platform->title_delete(platform->context, deletion.title_id);
    if (result != RC3DS_PLATFORM_OK)
        rc3ds_request_fail_platform(request, result, "could not delete the title");
    else
        rc3ds_request_reply(request, &RC3DS_TITLE_DELETE_RESPONSE_LAYOUT, NULL);
}

void rc3ds_agent_init(rc3ds_agent *agent, const rc3ds_platform *platform,
                      const rc3ds_file_system *files, uint64_t own_title_id)
{
    const rc3ds_route routes[RC3DS_AGENT_OWN_ROUTE_COUNT] = {
        {RC3DS_TYPE_DEVICE_INFO, handle_device_info, agent},
        {RC3DS_TYPE_INSTALL_BEGIN, handle_install_begin, agent},
        {RC3DS_TYPE_INSTALL_CHUNK, handle_install_chunk, agent},
        {RC3DS_TYPE_INSTALL_FINISH, handle_install_finish, agent},
        {RC3DS_TYPE_INSTALL_ABORT, handle_install_abort, agent},
        {RC3DS_TYPE_TITLE_LAUNCH, handle_title_launch, agent},
        {RC3DS_TYPE_TITLE_DELETE, handle_title_delete, agent},
        {RC3DS_TYPE_SCREENSHOT, rc3ds_screenshot_service_take, &agent->screenshots},
        {RC3DS_TYPE_SCREENSHOT_READ, rc3ds_screenshot_service_read, &agent->screenshots},
        {RC3DS_TYPE_SCREEN_CHANGES, rc3ds_screenshot_service_take_changes, &agent->screenshots},
    };

    agent->platform = platform;
    agent->own_title_id = own_title_id;
    agent->install = (rc3ds_install){0};
    rc3ds_file_service_init(&agent->files, files, agent->file_data, sizeof agent->file_data);
    rc3ds_pairing_init(&agent->pairing, platform, files);
    rc3ds_screenshot_service_init(&agent->screenshots,
                                  (rc3ds_screen_source){.show = platform->show_screens,
                                                        .context = platform->context,
                                                        .allocate = malloc});
    rc3ds_route *next = agent->routes;
    memcpy(next, routes, sizeof routes);
    next += RC3DS_AGENT_OWN_ROUTE_COUNT;
    memcpy(next, agent->files.routes, sizeof agent->files.routes);
    next += RC3DS_FILE_ROUTE_COUNT;
    memcpy(next, agent->pairing.routes, sizeof agent->pairing.routes);
}

void rc3ds_agent_connection_closed(rc3ds_agent *agent)
{
    abandon_install(agent);
    rc3ds_file_service_connection_closed(&agent->files);
    rc3ds_pairing_connection_closed(&agent->pairing);
}
