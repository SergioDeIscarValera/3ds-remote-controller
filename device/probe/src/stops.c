#include "rc3ds/stops.h"

#include <string.h>

static void take_leg(rc3ds_stops *stops)
{
    stops->leg = (rc3ds_stop_leg){0};
    if (stops->legs_done < stops->order.legs)
        rc3ds_message_decode(&RC3DS_STOP_LEG_LAYOUT,
                             stops->order.path + (size_t)stops->legs_done * RC3DS_STOP_LEG_SIZE,
                             RC3DS_STOP_LEG_SIZE, &stops->leg);
}

/* Takes in what is watched as it is now. Returns the last range that is not as it was, from 1,
   or 0. */
static uint32_t look(rc3ds_stops *stops)
{
    uint32_t changed = 0;
    uint8_t *seen = stops->seen;
    for (uint32_t index = 0; index < stops->order.range_count; index++) {
        const rc3ds_stops_range *range = &stops->order.ranges[index];
        if (memcmp(seen, range->start, range->size) != 0) {
            memcpy(seen, range->start, range->size);
            changed = index + 1;
        }
        seen += range->size;
    }
    return changed;
}

static bool sees_a_change(rc3ds_stops *stops)
{
    uint32_t changed = look(stops);
    if (changed == 0)
        return false;
    stops->changed = changed;
    stops->before = stops->last;
    return stops->order.legs == 0 && stops->order.stops_at_wanted;
}

void rc3ds_stops_set(rc3ds_stops *stops, const rc3ds_stops_order *order)
{
    stops->order = *order;
    stops->legs_done = 0;
    stops->here = (rc3ds_stop_pass){0};
    stops->before = (rc3ds_stop_pass){0};
    stops->last = (rc3ds_stop_pass){0};
    memset(stops->passes, 0, sizeof stops->passes);
    take_leg(stops);
    look(stops);
    stops->changed = 0;
}

bool rc3ds_stops_frame(rc3ds_stops *stops, uint32_t frame)
{
    bool stops_here = sees_a_change(stops);
    stops->frame = frame;
    memset(stops->passes, 0, sizeof stops->passes);
    return stops_here;
}

/* Whether the place ends the path. */
static bool goes_along(rc3ds_stops *stops, uint32_t place)
{
    if (stops->leg.place != place || --stops->leg.passes > 0)
        return false;
    stops->legs_done++;
    take_leg(stops);
    return stops->legs_done == stops->order.legs;
}

bool rc3ds_stops_pass(rc3ds_stops *stops, uint32_t place)
{
    if (place == 0 || place > RC3DS_STOPS_MOST)
        return false;
    bool is_wanted = place <= stops->order.wanted;
    bool ends = sees_a_change(stops);
    rc3ds_stop_pass pass = {place, stops->frame, ++stops->passes[place]};
    if (stops->order.legs > 0)
        ends = goes_along(stops, place);
    else if (is_wanted && stops->order.stops_at_wanted)
        ends = true;
    if (ends)
        stops->here = pass;
    else if (is_wanted)
        stops->before = pass;
    stops->last = pass;
    return ends;
}

void rc3ds_stops_init(rc3ds_stops_service *service, const rc3ds_stops_port *port,
                      const rc3ds_live *live)
{
    service->port = *port;
    service->live = live;
}

static void refuse(const rc3ds_request *request, rc3ds_stops_result result)
{
    const char *why = result == RC3DS_STOPS_BUSY
                          ? "the game must be held or stopped before its stops change"
                      : result == RC3DS_STOPS_NOT_STOPPED ? "the game is not at a stop"
                                                          : "this game runs no code to stop at";
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, why);
}

/* False when the ranges are too many, too long or not in the game's memory. */
static bool find_ranges(const rc3ds_live *live, const rc3ds_stops_set_request *wanted,
                        rc3ds_stops_order *order)
{
    const void *list;
    uint32_t left = RC3DS_STOPS_MOST_WATCHED;
    if (wanted->watched_count > RC3DS_STOPS_MOST_RANGES ||
        !rc3ds_live_find_list(live, wanted->watched, wanted->watched_count,
                              RC3DS_ADDRESS_RANGE_SIZE, &list))
        return false;
    for (uint32_t index = 0; index < wanted->watched_count; index++) {
        const void *start;
        rc3ds_address_range range = rc3ds_live_range_at(list, index);
        if (range.size > left || !rc3ds_live_find_list(live, range.address, range.size, 1, &start))
            return false;
        order->ranges[index] = (rc3ds_stops_range){start, range.size};
        left -= range.size;
    }
    order->range_count = wanted->watched_count;
    return true;
}

static void handle_set(void *context, const rc3ds_request *request)
{
    const rc3ds_stops_service *service = context;
    rc3ds_stops_set_request wanted;
    rc3ds_stops_set_response response = {0};
    const void *path;

    if (!rc3ds_request_decode(request, &RC3DS_STOPS_SET_REQUEST_LAYOUT, &wanted))
        return;
    if (wanted.wanted > RC3DS_STOPS_MOST ||
        !rc3ds_live_find_list(service->live, wanted.path, wanted.legs, RC3DS_STOP_LEG_SIZE,
                              &path)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a game has at most 256 stops, and the path to them lies in its memory");
        return;
    }
    rc3ds_stops_order order = {
        .path = path,
        .legs = wanted.legs,
        .wanted = wanted.wanted,
        .stops_at_wanted = wanted.stops_at_wanted != 0,
    };
    if (!find_ranges(service->live, &wanted, &order)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a game watches at most 8 ranges of its memory, of 256 bytes together");
        return;
    }
    rc3ds_stops_result result = service->port.set(service->port.context, &order, &response);
    if (result != RC3DS_STOPS_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_STOPS_SET_RESPONSE_LAYOUT, &response);
}

static void handle_status(void *context, const rc3ds_request *request)
{
    const rc3ds_stops_service *service = context;
    rc3ds_stops_status_request wanted;
    if (!rc3ds_request_decode(request, &RC3DS_STOPS_STATUS_REQUEST_LAYOUT, &wanted))
        return;
    uint32_t wait_ms =
        wanted.wait_ms < RC3DS_STOPS_MOST_WAIT_MS ? wanted.wait_ms : RC3DS_STOPS_MOST_WAIT_MS;
    rc3ds_stops_status_response status = service->port.status(service->port.context, wait_ms);
    rc3ds_request_reply(request, &RC3DS_STOPS_STATUS_RESPONSE_LAYOUT, &status);
}

static void handle_go_on(void *context, const rc3ds_request *request)
{
    const rc3ds_stops_service *service = context;
    if (!rc3ds_request_decode(request, &RC3DS_STOPS_GO_ON_REQUEST_LAYOUT, NULL))
        return;
    rc3ds_stops_result result = service->port.go_on(service->port.context);
    if (result != RC3DS_STOPS_DONE)
        refuse(request, result);
    else
        rc3ds_request_reply(request, &RC3DS_STOPS_GO_ON_RESPONSE_LAYOUT, NULL);
}

void rc3ds_stops_routes(rc3ds_stops_service *service, rc3ds_route *routes)
{
    routes[0] = (rc3ds_route){RC3DS_TYPE_STOPS_SET, handle_set, service};
    routes[1] = (rc3ds_route){RC3DS_TYPE_STOPS_STATUS, handle_status, service};
    routes[2] = (rc3ds_route){RC3DS_TYPE_STOPS_GO_ON, handle_go_on, service};
}
