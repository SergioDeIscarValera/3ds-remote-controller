#include "check.h"
#include "rc3ds/stops.h"

#include <string.h>

enum { LINE = 1, OTHER_LINE = 2, ON_THE_WAY = 3, WANTED = 2, LEGS = 3 };

static rc3ds_stops stops;
static uint8_t path[LEGS * RC3DS_STOP_LEG_SIZE];

static void leg(uint32_t index, uint32_t place, uint32_t passes)
{
    size_t written;
    rc3ds_message_encode(&RC3DS_STOP_LEG_LAYOUT, &(rc3ds_stop_leg){place, passes},
                         path + index * RC3DS_STOP_LEG_SIZE, RC3DS_STOP_LEG_SIZE, &written);
}

static void stop_at_the_first(void)
{
    rc3ds_stops_set(&stops, &(rc3ds_stops_order){.wanted = WANTED, .stops_at_wanted = true});
}

static void follow_the_path(uint32_t legs)
{
    rc3ds_stops_set(&stops, &(rc3ds_stops_order){.path = path, .legs = legs, .wanted = WANTED});
}

static bool is(const rc3ds_stop_pass *pass, uint32_t place, uint32_t frame, uint32_t passes)
{
    return pass->place == place && pass->frame == frame && pass->passes == passes;
}

static void stops_at_the_first_place_that_is_wanted(void)
{
    rc3ds_stops_frame(&stops, 7);
    stop_at_the_first();

    CHECK(!rc3ds_stops_pass(&stops, ON_THE_WAY));
    CHECK(rc3ds_stops_pass(&stops, OTHER_LINE));
    CHECK(is(&stops.here, OTHER_LINE, 7, 1));
    CHECK(stops.before.place == 0);
}

static void stops_at_the_end_of_a_path_and_tells_what_came_before(void)
{
    rc3ds_stops_frame(&stops, 7);
    leg(0, LINE, 2);
    leg(1, ON_THE_WAY, 1);
    leg(2, LINE, 1);
    follow_the_path(3);

    CHECK(!rc3ds_stops_pass(&stops, ON_THE_WAY));
    CHECK(!rc3ds_stops_pass(&stops, LINE));
    CHECK(!rc3ds_stops_pass(&stops, LINE));
    CHECK(!rc3ds_stops_pass(&stops, LINE));
    CHECK(!rc3ds_stops_pass(&stops, OTHER_LINE));
    CHECK(!rc3ds_stops_pass(&stops, ON_THE_WAY));
    CHECK(rc3ds_stops_pass(&stops, LINE));
    CHECK(is(&stops.here, LINE, 7, 4));
    CHECK(is(&stops.before, OTHER_LINE, 7, 1));
    CHECK(!rc3ds_stops_pass(&stops, LINE));
}

static void a_path_leads_through_more_than_one_frame(void)
{
    rc3ds_stops_frame(&stops, 7);
    leg(0, LINE, 3);
    follow_the_path(1);

    CHECK(!rc3ds_stops_pass(&stops, LINE));
    CHECK(!rc3ds_stops_pass(&stops, LINE));
    rc3ds_stops_frame(&stops, 8);
    CHECK(rc3ds_stops_pass(&stops, LINE));
    CHECK(is(&stops.here, LINE, 8, 1));
    CHECK(is(&stops.before, LINE, 7, 2));
}

static void a_game_with_nowhere_to_stop_only_tells_where_it_was_last(void)
{
    rc3ds_stops_frame(&stops, 7);
    rc3ds_stops_set(&stops, &(rc3ds_stops_order){.wanted = WANTED});

    CHECK(!rc3ds_stops_pass(&stops, LINE));
    CHECK(!rc3ds_stops_pass(&stops, ON_THE_WAY));
    CHECK(is(&stops.before, LINE, 7, 1));
}

static void another_order_counts_anew(void)
{
    rc3ds_stops_frame(&stops, 7);
    stop_at_the_first();
    CHECK(rc3ds_stops_pass(&stops, LINE));
    stop_at_the_first();

    CHECK(stops.here.place == 0);
    CHECK(rc3ds_stops_pass(&stops, LINE));
    CHECK(is(&stops.here, LINE, 7, 1));
}

static void a_place_with_a_number_out_of_range_is_none(void)
{
    stop_at_the_first();
    CHECK(!rc3ds_stops_pass(&stops, 0));
    CHECK(!rc3ds_stops_pass(&stops, RC3DS_STOPS_MOST + 1));
}

int main(void)
{
    RUN(stops_at_the_first_place_that_is_wanted);
    RUN(stops_at_the_end_of_a_path_and_tells_what_came_before);
    RUN(a_path_leads_through_more_than_one_frame);
    RUN(a_game_with_nowhere_to_stop_only_tells_where_it_was_last);
    RUN(another_order_counts_anew);
    RUN(a_place_with_a_number_out_of_range_is_none);
    return check_failures != 0;
}
