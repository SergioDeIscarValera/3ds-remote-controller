#include "check.h"
#include "rc3ds/launch.h"

#include <string.h>

#define AGENT 0x000400000F3D5A00u

static void the_bytes_are_the_ones_the_agent_has_always_sent(void)
{
    static const uint8_t expected[RC3DS_LAUNCH_ARGUMENT_SIZE] = {
        'R', 'C', '3', 'D', 0x00, 0x5A, 0x3D, 0x0F, 0x00, 0x00, 0x04, 0x00,
    };
    uint8_t written[RC3DS_LAUNCH_ARGUMENT_SIZE];

    rc3ds_launch_argument_write(AGENT, written);

    CHECK(memcmp(written, expected, sizeof expected) == 0);
}

static void a_written_argument_reads_back_inside_a_larger_buffer(void)
{
    uint8_t deliver[0x300] = {0};
    uint64_t title_id = 0;

    rc3ds_launch_argument_write(AGENT, deliver);

    CHECK(rc3ds_launch_argument_read(deliver, sizeof deliver, &title_id));
    CHECK(title_id == AGENT);
}

static void a_cold_boot_or_a_stranger_is_not_the_agent(void)
{
    uint8_t argument[RC3DS_LAUNCH_ARGUMENT_SIZE] = {0};
    uint64_t title_id = 7;

    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id));

    rc3ds_launch_argument_write(AGENT, argument);
    argument[0] ^= 1u;
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id));

    rc3ds_launch_argument_write(0, argument);
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument, &title_id));

    rc3ds_launch_argument_write(AGENT, argument);
    CHECK(!rc3ds_launch_argument_read(argument, sizeof argument - 1, &title_id));
    CHECK(title_id == 7);
}

int main(void)
{
    RUN(the_bytes_are_the_ones_the_agent_has_always_sent);
    RUN(a_written_argument_reads_back_inside_a_larger_buffer);
    RUN(a_cold_boot_or_a_stranger_is_not_the_agent);
    return check_failures == 0 ? 0 : 1;
}
