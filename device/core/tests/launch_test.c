#include "check.h"
#include "rc3ds/launch.h"

#include <string.h>

#define AGENT 0x000400000F3D5A00u

static void the_bytes_are_the_ones_the_agent_has_always_sent_then_the_flags(void)
{
    static const uint8_t expected[RC3DS_LAUNCH_ARGUMENT_SIZE] = {
        'R', 'C', '3', 'D', 0x00, 0x5A, 0x3D, 0x0F, 0x00, 0x00, 0x04, 0x00, RC3DS_LAUNCH_PAUSED,
    };
    uint8_t written[RC3DS_LAUNCH_ARGUMENT_SIZE];

    rc3ds_launch_argument_write(AGENT, RC3DS_LAUNCH_PAUSED, written);

    CHECK(memcmp(written, expected, sizeof expected) == 0);
}

static void a_written_argument_reads_back_inside_a_larger_buffer(void)
{
    uint8_t deliver[0x300] = {0};
    uint64_t title_id = 0;
    uint8_t flags = 0;

    rc3ds_launch_argument_write(AGENT, RC3DS_LAUNCH_PAUSED, deliver);

    CHECK(rc3ds_launch_argument_read(deliver, sizeof deliver, &title_id, &flags));
    CHECK(title_id == AGENT && flags == RC3DS_LAUNCH_PAUSED);
}

static void an_agent_from_before_the_flags_reads_as_no_flags(void)
{
    uint8_t deliver[0x300] = {0};
    uint64_t title_id = 0;
    uint8_t flags = 0xFF;
    rc3ds_launch_argument_write(AGENT, RC3DS_LAUNCH_PAUSED, deliver);
    deliver[RC3DS_LAUNCH_ARGUMENT_SIZE - 1] = 0;

    CHECK(rc3ds_launch_argument_read(deliver, sizeof deliver, &title_id, &flags));
    CHECK(title_id == AGENT && flags == 0);
}

static void a_cold_boot_or_a_stranger_is_not_the_agent(void)
{
    uint8_t argument[RC3DS_LAUNCH_ARGUMENT_SIZE] = {0};
    uint64_t title_id = 7;
    uint8_t flags = 9;

    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id, &flags));

    rc3ds_launch_argument_write(AGENT, 0, argument);
    argument[0] ^= 1u;
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id, &flags));

    rc3ds_launch_argument_write(0, 0, argument);
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id, &flags));

    rc3ds_launch_argument_write(AGENT, 0, argument);
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument - 1, &title_id, &flags));
    CHECK(title_id == 7 && flags == 9);
}

int main(void)
{
    RUN(the_bytes_are_the_ones_the_agent_has_always_sent_then_the_flags);
    RUN(a_written_argument_reads_back_inside_a_larger_buffer);
    RUN(an_agent_from_before_the_flags_reads_as_no_flags);
    RUN(a_cold_boot_or_a_stranger_is_not_the_agent);
    return check_failures == 0 ? 0 : 1;
}
