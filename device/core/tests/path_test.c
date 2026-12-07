#include "check.h"
#include "rc3ds/path.h"

#include <string.h>

static char out[RC3DS_PATH_CAPACITY];

static bool accepts(const char *text)
{
    rc3ds_span path = {(const uint8_t *)text, (uint32_t)strlen(text)};
    return rc3ds_path_copy(path, out) && strcmp(out, text) == 0;
}

static bool rejects(const char *text, size_t length)
{
    rc3ds_span path = {(const uint8_t *)text, (uint32_t)length};
    return !rc3ds_path_copy(path, out);
}

#define REJECTS(text) rejects(text, sizeof(text) - 1)

static void accepts_absolute_paths(void)
{
    CHECK(accepts("/"));
    CHECK(accepts("/3ds"));
    CHECK(accepts("/3ds/game/save.bin"));
    CHECK(accepts("/.hidden/..dots/a..b"));
    CHECK(accepts("/música/ñ.txt"));
}

static void rejects_relative_and_empty_paths(void)
{
    CHECK(REJECTS(""));
    CHECK(REJECTS("3ds/game"));
    CHECK(REJECTS("sdmc:/3ds"));
}

static void rejects_empty_dot_and_dot_dot_components(void)
{
    CHECK(REJECTS("//"));
    CHECK(REJECTS("/3ds//game"));
    CHECK(REJECTS("/3ds/"));
    CHECK(REJECTS("/."));
    CHECK(REJECTS("/3ds/./game"));
    CHECK(REJECTS("/.."));
    CHECK(REJECTS("/3ds/../../etc"));
    CHECK(REJECTS("/3ds/.."));
}

static void rejects_nul_backslash_and_colon(void)
{
    CHECK(REJECTS("/3ds\\game"));
    CHECK(REJECTS("/3ds/sdmc:"));
    CHECK(rejects("/3ds\0/x", 7));
}

static void the_length_limit_is_exact(void)
{
    char longest[RC3DS_PATH_MAX_LENGTH + 2];
    memset(longest, 'a', sizeof longest);
    longest[0] = '/';
    longest[RC3DS_PATH_MAX_LENGTH] = '\0';
    CHECK(accepts(longest));

    longest[RC3DS_PATH_MAX_LENGTH] = 'a';
    CHECK(rejects(longest, RC3DS_PATH_MAX_LENGTH + 1));
}

int main(void)
{
    RUN(accepts_absolute_paths);
    RUN(rejects_relative_and_empty_paths);
    RUN(rejects_empty_dot_and_dot_dot_components);
    RUN(rejects_nul_backslash_and_colon);
    RUN(the_length_limit_is_exact);
    return check_failures == 0 ? 0 : 1;
}
