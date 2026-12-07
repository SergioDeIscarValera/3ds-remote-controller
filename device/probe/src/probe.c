#include "rc3ds/probe.h"

#include "rc3ds/messages.h"

static void handle_stop(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;

    if (!rc3ds_request_decode(request, &RC3DS_PROBE_STOP_REQUEST_LAYOUT, NULL))
        return;
    atomic_store(&probe->stop_requested, true);
    rc3ds_request_reply(request, &RC3DS_PROBE_STOP_RESPONSE_LAYOUT, NULL);
}

void rc3ds_probe_init(rc3ds_probe *probe)
{
    atomic_init(&probe->stop_requested, false);
    probe->routes[0] = (rc3ds_route){RC3DS_TYPE_PROBE_STOP, handle_stop, probe};
}

bool rc3ds_probe_stop_requested(rc3ds_probe *probe)
{
    return atomic_load(&probe->stop_requested);
}
