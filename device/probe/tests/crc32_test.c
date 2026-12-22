#include "check.h"
#include "rc3ds/crc32.h"

static void matches_the_known_check_values(void)
{
    CHECK(rc3ds_crc32((const uint8_t *)"123456789", 9) == 0xCBF43926u);
    CHECK(rc3ds_crc32((const uint8_t *)"a", 1) == 0xE8B7BE43u);
    CHECK(rc3ds_crc32(NULL, 0) == 0);
}

int main(void)
{
    RUN(matches_the_known_check_values);
    return check_failures == 0 ? 0 : 1;
}
