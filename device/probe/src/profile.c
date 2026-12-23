#include "rc3ds/profile.h"

static void refuse(const rc3ds_request *request, rc3ds_profile_result result)
{
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                       result == RC3DS_PROFILE_NO_ROOM
                           ? "the game's heap leaves no room for a trace"
                           : "the game did not reach its main loop in time; ask again");
}

static void handle_start(void *context, const rc3ds_request *request)
{
    const rc3ds_profile_port *port = context;
    rc3ds_profile_start_request wanted;
    rc3ds_profile_start_response started = {0};

    if (!rc3ds_request_decode(request, &RC3DS_PROFILE_START_REQUEST_LAYOUT, &wanted))
        return;
    rc3ds_profile_result result = port->start(port->context, wanted.room, &started);
    if (result != RC3DS_PROFILE_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_PROFILE_START_RESPONSE_LAYOUT, &started);
}

static void handle_stop(void *context, const rc3ds_request *request)
{
    const rc3ds_profile_port *port = context;
    rc3ds_profile_stop_response stopped = {0};

    if (!rc3ds_request_decode(request, &RC3DS_PROFILE_STOP_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_profile_result result = port->stop(port->context, &stopped);
    if (result != RC3DS_PROFILE_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_PROFILE_STOP_RESPONSE_LAYOUT, &stopped);
}

void rc3ds_profile_routes(rc3ds_profile_port *port, rc3ds_route *routes)
{
    routes[0] = (rc3ds_route){RC3DS_TYPE_PROFILE_START, handle_start, port};
    routes[1] = (rc3ds_route){RC3DS_TYPE_PROFILE_STOP, handle_stop, port};
}
