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

static void handle_log_read(void *context, const rc3ds_request *request)
{
    rc3ds_probe *probe = context;
    rc3ds_log_read_request read;
    uint32_t start = 0;

    if (!rc3ds_request_decode(request, &RC3DS_LOG_READ_REQUEST_LAYOUT, &read))
        return;
    size_t length =
        rc3ds_log_read(probe->log, read.cursor, probe->text, sizeof probe->text, &start);
    rc3ds_log_read_response response = {
        .start = start,
        .next = start + (uint32_t)length,
        .text = {probe->text, (uint32_t)length},
    };
    rc3ds_request_reply(request, &RC3DS_LOG_READ_RESPONSE_LAYOUT, &response);
}

void rc3ds_probe_init(rc3ds_probe *probe, rc3ds_log *log)
{
    atomic_init(&probe->stop_requested, false);
    probe->log = log;
    probe->routes[0] = (rc3ds_route){RC3DS_TYPE_PROBE_STOP, handle_stop, probe};
    probe->routes[1] = (rc3ds_route){RC3DS_TYPE_LOG_READ, handle_log_read, probe};
}

bool rc3ds_probe_stop_requested(rc3ds_probe *probe)
{
    return atomic_load(&probe->stop_requested);
}
