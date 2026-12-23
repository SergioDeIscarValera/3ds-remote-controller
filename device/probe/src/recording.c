#include "rc3ds/recording.h"

void rc3ds_recording_init(rc3ds_recording *recording, const rc3ds_recording_port *port,
                          const rc3ds_live *live)
{
    recording->port = *port;
    recording->live = live;
}

rc3ds_address_range rc3ds_recording_range_at(const uint8_t *ranges, uint32_t index)
{
    rc3ds_address_range range = {0};
    rc3ds_message_decode(&RC3DS_ADDRESS_RANGE_LAYOUT,
                         ranges + (size_t)index * RC3DS_ADDRESS_RANGE_SIZE,
                         RC3DS_ADDRESS_RANGE_SIZE, &range);
    return range;
}

static void refuse(const rc3ds_request *request, rc3ds_recording_result result)
{
    switch (result) {
    case RC3DS_RECORDING_DONE:
        return;
    case RC3DS_RECORDING_NO_ROOM:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "the game's heap leaves no room for what its memory holds");
        return;
    case RC3DS_RECORDING_NO_FRAME:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "the game did not reach its main loop in time; ask again");
        return;
    case RC3DS_RECORDING_NOT_THERE:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "the frame is not recorded");
        return;
    case RC3DS_RECORDING_CANNOT_LEAVE:
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE,
                           "the crash was not on the game's main thread, inside its main loop");
        return;
    }
}

static void handle_start(void *context, const rc3ds_request *request)
{
    const rc3ds_recording *recording = context;
    rc3ds_recording_start_request wanted;
    const void *except;
    uint32_t room = 0;

    if (!rc3ds_request_decode(request, &RC3DS_RECORDING_START_REQUEST_LAYOUT, &wanted))
        return;
    if (wanted.interval == 0 ||
        !rc3ds_live_find_list(recording->live, wanted.except_ranges, wanted.except_count,
                              RC3DS_ADDRESS_RANGE_SIZE, &except)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a recording needs an interval of at least 1 frame, and exceptions "
                           "that lie in the game's memory");
        return;
    }
    rc3ds_recording_order order = {
        .except = except,
        .except_count = wanted.except_count,
        .interval = wanted.interval,
        .room = wanted.room,
    };
    rc3ds_recording_result result = recording->port.start(recording->port.context, &order, &room);
    if (result != RC3DS_RECORDING_DONE) {
        refuse(request, result);
        return;
    }
    rc3ds_recording_start_response response = {.room = room};
    rc3ds_request_reply(request, &RC3DS_RECORDING_START_RESPONSE_LAYOUT, &response);
}

static void handle_stop(void *context, const rc3ds_request *request)
{
    const rc3ds_recording *recording = context;
    if (!rc3ds_request_decode(request, &RC3DS_RECORDING_STOP_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_recording_result result = recording->port.stop(recording->port.context);
    if (result != RC3DS_RECORDING_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_RECORDING_STOP_RESPONSE_LAYOUT, NULL);
}

static void handle_keep(void *context, const rc3ds_request *request)
{
    const rc3ds_recording *recording = context;
    if (!rc3ds_request_decode(request, &RC3DS_RECORDING_KEEP_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_recording_result result = recording->port.keep(recording->port.context);
    if (result != RC3DS_RECORDING_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_RECORDING_KEEP_RESPONSE_LAYOUT, NULL);
}

static void handle_status(void *context, const rc3ds_request *request)
{
    const rc3ds_recording *recording = context;
    if (!rc3ds_request_decode(request, &RC3DS_RECORDING_STATUS_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_recording_status_response status = recording->port.status(recording->port.context);
    rc3ds_request_reply(request, &RC3DS_RECORDING_STATUS_RESPONSE_LAYOUT, &status);
}

static void handle_go(void *context, const rc3ds_request *request)
{
    const rc3ds_recording *recording = context;
    rc3ds_recording_go_request wanted;
    const void *watched;
    uint32_t moment = 0;

    if (!rc3ds_request_decode(request, &RC3DS_RECORDING_GO_REQUEST_LAYOUT, &wanted))
        return;
    if (wanted.until != 0 && wanted.until <= wanted.frame) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a loop ends after the frame it starts from");
        return;
    }
    if (!rc3ds_live_find_list(recording->live, wanted.watch_address, wanted.watch_size, 1,
                              &watched)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "what to watch does not lie in the game's memory");
        return;
    }
    rc3ds_replay replay = {
        .frame = wanted.frame,
        .until = wanted.until == 0 ? RC3DS_RECORDER_NOWHERE : wanted.until,
        .watched = watched,
        .watched_size = wanted.watch_size,
    };
    rc3ds_recording_result result = recording->port.go(recording->port.context, &replay, &moment);
    if (result != RC3DS_RECORDING_DONE) {
        refuse(request, result);
        return;
    }
    rc3ds_recording_go_response response = {.moment = moment};
    rc3ds_request_reply(request, &RC3DS_RECORDING_GO_RESPONSE_LAYOUT, &response);
}

void rc3ds_recording_routes(rc3ds_recording *recording, rc3ds_route *routes)
{
    routes[0] = (rc3ds_route){RC3DS_TYPE_RECORDING_START, handle_start, recording};
    routes[1] = (rc3ds_route){RC3DS_TYPE_RECORDING_STOP, handle_stop, recording};
    routes[2] = (rc3ds_route){RC3DS_TYPE_RECORDING_STATUS, handle_status, recording};
    routes[3] = (rc3ds_route){RC3DS_TYPE_RECORDING_GO, handle_go, recording};
    routes[4] = (rc3ds_route){RC3DS_TYPE_RECORDING_KEEP, handle_keep, recording};
}
