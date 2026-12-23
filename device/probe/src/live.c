#include "rc3ds/live.h"

#include "rc3ds/crc32.h"
#include "rc3ds/frame.h"

void rc3ds_live_init(rc3ds_live *live, const rc3ds_live_port *port)
{
    live->port = *port;
    live->reserved = 0;
}

uint32_t rc3ds_live_copy_count(rc3ds_span copies)
{
    return copies.length / RC3DS_MEMORY_COPY_SIZE;
}

rc3ds_memory_copy rc3ds_live_copy_at(rc3ds_span copies, uint32_t index)
{
    rc3ds_memory_copy copy = {0};
    rc3ds_message_decode(&RC3DS_MEMORY_COPY_LAYOUT,
                         copies.data + (size_t)index * RC3DS_MEMORY_COPY_SIZE,
                         RC3DS_MEMORY_COPY_SIZE, &copy);
    return copy;
}

static void refuse(const rc3ds_request *request, rc3ds_live_result result)
{
    switch (result) {
    case RC3DS_LIVE_DONE:
        return;
    case RC3DS_LIVE_UNREACHABLE:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the game has no such memory, or may not write it");
        return;
    case RC3DS_LIVE_NO_FRAME:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "the game did not reach its main loop in time; ask again");
        return;
    case RC3DS_LIVE_NOT_CRASHED:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "the game has not crashed");
        return;
    case RC3DS_LIVE_CANNOT_RESUME:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE,
                           "the crash was not on the game's main thread, inside its main loop");
        return;
    }
}

static void handle_info(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    if (!rc3ds_request_decode(request, &RC3DS_LIVE_INFO_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_live_frame frame = live->port.frame(live->port.context);
    rc3ds_live_info_response info = {
        .run = live->port.run,
        .islands = live->port.islands,
        .islands_size = live->port.islands_size,
        .reserved = live->reserved,
        .loop = frame.loop,
        .stack = frame.stack,
        .stack_size = frame.stack_size,
        .starts = live->port.starts(live->port.context),
    };
    rc3ds_request_reply(request, &RC3DS_LIVE_INFO_RESPONSE_LAYOUT, &info);
}

static void handle_read(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    rc3ds_memory_read_request read;
    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_READ_REQUEST_LAYOUT, &read))
        return;
    if (read.length > RC3DS_FRAME_MAX_PAYLOAD) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a read gives at most 65536 bytes");
        return;
    }
    const void *bytes = live->port.reach(live->port.context, read.address, read.length);
    if (bytes == NULL) {
        refuse(request, RC3DS_LIVE_UNREACHABLE);
        return;
    }
    rc3ds_memory_read_response response = {.data = {bytes, read.length}};
    rc3ds_request_reply(request, &RC3DS_MEMORY_READ_RESPONSE_LAYOUT, &response);
}

static void handle_write(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    rc3ds_memory_write_request write;
    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_WRITE_REQUEST_LAYOUT, &write))
        return;
    if (!live->port.write(live->port.context, write.address, write.data)) {
        refuse(request, RC3DS_LIVE_UNREACHABLE);
        return;
    }
    rc3ds_request_reply(request, &RC3DS_MEMORY_WRITE_RESPONSE_LAYOUT, NULL);
}

static void handle_digest(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    rc3ds_memory_digest_request range;
    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_DIGEST_REQUEST_LAYOUT, &range))
        return;
    const void *bytes = live->port.reach(live->port.context, range.address, range.length);
    if (bytes == NULL) {
        refuse(request, RC3DS_LIVE_UNREACHABLE);
        return;
    }
    rc3ds_memory_digest_response response = {.crc32 = rc3ds_crc32(bytes, range.length)};
    rc3ds_request_reply(request, &RC3DS_MEMORY_DIGEST_RESPONSE_LAYOUT, &response);
}

static void handle_reserve(void *context, const rc3ds_request *request)
{
    rc3ds_live *live = context;
    rc3ds_memory_reserve_request wanted;
    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_RESERVE_REQUEST_LAYOUT, &wanted))
        return;
    uint32_t address = wanted.size == 0 ? 0 : live->port.reserve(live->port.context, wanted.size);
    if (address == 0) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "the game's heap has no room for it");
        return;
    }
    live->reserved += wanted.size;
    rc3ds_memory_reserve_response response = {.address = address};
    rc3ds_request_reply(request, &RC3DS_MEMORY_RESERVE_RESPONSE_LAYOUT, &response);
}

static void handle_patch(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    rc3ds_memory_patch_request patch;
    if (!rc3ds_request_decode(request, &RC3DS_MEMORY_PATCH_REQUEST_LAYOUT, &patch))
        return;
    if (patch.copies.length % RC3DS_MEMORY_COPY_SIZE != 0) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_MALFORMED_PAYLOAD, "malformed copies");
        return;
    }
    rc3ds_live_result result = live->port.patch(live->port.context, patch.copies);
    if (result != RC3DS_LIVE_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_MEMORY_PATCH_RESPONSE_LAYOUT, NULL);
}

static void handle_resume(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    if (!rc3ds_request_decode(request, &RC3DS_CRASH_RESUME_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_live_result result = live->port.resume(live->port.context);
    if (result != RC3DS_LIVE_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_CRASH_RESUME_RESPONSE_LAYOUT, NULL);
}

bool rc3ds_live_find_list(const rc3ds_live *live, uint32_t address, uint32_t count, uint32_t size,
                          const void **list)
{
    *list = NULL;
    if (count == 0)
        return true;
    if (count <= UINT32_MAX / size)
        *list = live->port.reach(live->port.context, address, count * size);
    return *list != NULL;
}

rc3ds_address_range rc3ds_live_range_at(const uint8_t *ranges, uint32_t index)
{
    rc3ds_address_range range = {0};
    rc3ds_message_decode(&RC3DS_ADDRESS_RANGE_LAYOUT,
                         ranges + (size_t)index * RC3DS_ADDRESS_RANGE_SIZE,
                         RC3DS_ADDRESS_RANGE_SIZE, &range);
    return range;
}

static void handle_restart(void *context, const rc3ds_request *request)
{
    const rc3ds_live *live = context;
    rc3ds_game_restart_request wanted;
    if (!rc3ds_request_decode(request, &RC3DS_GAME_RESTART_REQUEST_LAYOUT, &wanted))
        return;
    const void *copies;
    const void *constructors;
    bool found = rc3ds_live_find_list(live, wanted.copies, wanted.copy_count,
                                      RC3DS_MEMORY_COPY_SIZE, &copies) &&
                 rc3ds_live_find_list(live, wanted.constructors, wanted.constructor_count,
                                      sizeof(uint32_t), &constructors);
    if (!found) {
        refuse(request, RC3DS_LIVE_UNREACHABLE);
        return;
    }
    rc3ds_live_restart restart = {
        .copies = {copies, wanted.copy_count * RC3DS_MEMORY_COPY_SIZE},
        .constructors = constructors,
        .constructor_count = wanted.constructor_count,
        .paused = wanted.paused != 0,
    };
    rc3ds_live_result result = live->port.restart(live->port.context, &restart);
    if (result != RC3DS_LIVE_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_GAME_RESTART_RESPONSE_LAYOUT, NULL);
}

void rc3ds_live_routes(rc3ds_live *live, rc3ds_route *routes)
{
    routes[0] = (rc3ds_route){RC3DS_TYPE_LIVE_INFO, handle_info, live};
    routes[1] = (rc3ds_route){RC3DS_TYPE_MEMORY_READ, handle_read, live};
    routes[2] = (rc3ds_route){RC3DS_TYPE_MEMORY_WRITE, handle_write, live};
    routes[3] = (rc3ds_route){RC3DS_TYPE_MEMORY_DIGEST, handle_digest, live};
    routes[4] = (rc3ds_route){RC3DS_TYPE_MEMORY_RESERVE, handle_reserve, live};
    routes[5] = (rc3ds_route){RC3DS_TYPE_MEMORY_PATCH, handle_patch, live};
    routes[6] = (rc3ds_route){RC3DS_TYPE_CRASH_RESUME, handle_resume, live};
    routes[7] = (rc3ds_route){RC3DS_TYPE_GAME_RESTART, handle_restart, live};
}
