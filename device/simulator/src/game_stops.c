#include "game_stops.h"

static rc3ds_stops_result set(void *context, const rc3ds_stops_order *order,
                              rc3ds_stops_set_response *response)
{
    (void)context;
    (void)order;
    (void)response;
    return RC3DS_STOPS_NO_CODE;
}

static rc3ds_stops_status_response status(void *context, uint32_t wait_ms)
{
    (void)context;
    (void)wait_ms;
    return (rc3ds_stops_status_response){0};
}

static rc3ds_stops_result go_on(void *context)
{
    (void)context;
    return RC3DS_STOPS_NOT_STOPPED;
}

rc3ds_stops_port game_stops_open(void)
{
    return (rc3ds_stops_port){.set = set, .status = status, .go_on = go_on};
}
