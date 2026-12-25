#include "rc3ds/burst.h"

#define US_PER_MS 1000u
#define LOST_UNTIL_IT_HURRIES 3u
#define MOST_QUIET_MS 60000u
/* What a reply to burst_picture has room for beside its other fields. */
#define FIRST_CHUNK_SIZE (RC3DS_FRAME_MAX_PAYLOAD - 16u)

void rc3ds_burst_plan_begin(rc3ds_burst_plan *plan, const rc3ds_burst_request *order,
                            uint32_t heard, uint64_t now_us)
{
    plan->wanted = order->pictures;
    plan->quiet_us = order->quiet_ms * US_PER_MS;
    plan->heard = heard;
    plan->quiet_since_us = now_us;
    plan->presented = 0;
    plan->began = false;
    plan->drawn_over = 0;
    plan->kept = 0;
}

bool rc3ds_burst_plan_wants(rc3ds_burst_plan *plan, uint32_t heard, uint64_t now_us)
{
    plan->presented++;
    if (plan->began)
        return !rc3ds_burst_plan_done(plan);
    if (heard != plan->heard) {
        plan->heard = heard;
        plan->quiet_since_us = now_us;
    }
    plan->began = now_us - plan->quiet_since_us >= plan->quiet_us;
    return plan->began;
}

void rc3ds_burst_plan_keep(rc3ds_burst_plan *plan, uint32_t number, uint64_t presented_us)
{
    if (plan->kept == 0) {
        plan->first_number = number;
        plan->first_us = presented_us;
    }
    plan->marks[plan->kept++] = (rc3ds_burst_mark){
        .number = number - plan->first_number,
        .us = (uint32_t)(presented_us - plan->first_us),
    };
}

void rc3ds_burst_plan_lose(rc3ds_burst_plan *plan)
{
    plan->drawn_over++;
    if (plan->drawn_over <= LOST_UNTIL_IT_HURRIES)
        plan->kept = 0;
}

bool rc3ds_burst_plan_hurries(const rc3ds_burst_plan *plan)
{
    return plan->drawn_over >= LOST_UNTIL_IT_HURRIES;
}

bool rc3ds_burst_plan_done(const rc3ds_burst_plan *plan)
{
    return plan->kept == plan->wanted;
}

static void end(rc3ds_burst *burst)
{
    burst->kept = burst->port.end(burst->port.context);
    burst->under_way = false;
}

static void tell(const rc3ds_burst *burst, const rc3ds_request *request)
{
    const rc3ds_burst_plan *plan = burst->kept.plan;
    rc3ds_burst_response response = {
        .format = burst->kept.screen.format,
        .width = burst->kept.screen.width,
        .height = burst->kept.screen.height,
        .pictures = plan != NULL ? (uint16_t)plan->kept : 0,
        .presented = plan != NULL ? plan->presented : 0,
        .began = plan != NULL && plan->began,
        .hurried = plan != NULL && rc3ds_burst_plan_hurries(plan),
    };
    rc3ds_request_reply(request, &RC3DS_BURST_RESPONSE_LAYOUT, &response);
}

static void handle_burst(void *context, const rc3ds_request *request)
{
    rc3ds_burst *burst = context;
    rc3ds_burst_request order;

    if (!rc3ds_request_decode(request, &RC3DS_BURST_REQUEST_LAYOUT, &order))
        return;
    if (order.pictures > RC3DS_BURST_PICTURES_MOST || order.quiet_ms > MOST_QUIET_MS ||
        order.screen > RC3DS_SCREEN_BOTTOM) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "a burst is of at most 64 pictures of one screen, after a minute of "
                           "quiet at most");
        return;
    }
    if (burst->under_way) {
        end(burst);
        tell(burst, &burst->asked);
    }
    if (order.pictures == 0) {
        tell(burst, request);
        return;
    }
    burst->kept = (rc3ds_burst_pictures){0};
    const char *trouble = burst->port.begin(burst->port.context, &order);
    if (trouble != NULL) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED, trouble);
        return;
    }
    burst->under_way = true;
    burst->asked = *request;
}

void rc3ds_burst_tend(rc3ds_burst *burst)
{
    if (!burst->under_way || !burst->port.done(burst->port.context))
        return;
    end(burst);
    tell(burst, &burst->asked);
}

void rc3ds_burst_abandon(rc3ds_burst *burst)
{
    if (burst->under_way)
        end(burst);
}

static void handle_picture(void *context, const rc3ds_request *request)
{
    rc3ds_burst *burst = context;
    const rc3ds_burst_pictures *kept = &burst->kept;
    rc3ds_burst_picture_request wanted;
    rc3ds_span block;

    if (!rc3ds_request_decode(request, &RC3DS_BURST_PICTURE_REQUEST_LAYOUT, &wanted))
        return;
    if (kept->plan == NULL || wanted.index >= kept->plan->kept) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE,
                           "the last burst kept no such picture");
        return;
    }
    rc3ds_screen picture = kept->screen;
    picture.pixels = kept->pixels + (size_t)wanted.index * rc3ds_screen_size(&kept->screen);
    if (!rc3ds_screenshot_service_serve(burst->screenshots, &picture, &block)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_OPERATION_FAILED,
                           "not enough memory to encode the picture");
        return;
    }
    const rc3ds_burst_mark *mark = &kept->plan->marks[wanted.index];
    rc3ds_burst_picture_response response = {
        .number = mark->number,
        .us = mark->us,
        .size = block.length,
        .data = {block.data, block.length < FIRST_CHUNK_SIZE ? block.length : FIRST_CHUNK_SIZE},
    };
    rc3ds_request_reply(request, &RC3DS_BURST_PICTURE_RESPONSE_LAYOUT, &response);
}

void rc3ds_burst_init(rc3ds_burst *burst, const rc3ds_burst_port *port,
                      rc3ds_screenshot_service *screenshots)
{
    *burst = (rc3ds_burst){.port = *port, .screenshots = screenshots};
}

void rc3ds_burst_routes(rc3ds_burst *burst, rc3ds_route *routes)
{
    routes[0] = (rc3ds_route){RC3DS_TYPE_BURST, handle_burst, burst};
    routes[1] = (rc3ds_route){RC3DS_TYPE_BURST_PICTURE, handle_picture, burst};
}
