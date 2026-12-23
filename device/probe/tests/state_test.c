#include "check.h"
#include "rc3ds/state.h"

#include <string.h>
#include <threads.h>

#define STRESS_FRAMES 200000u

static rc3ds_state state;
static rc3ds_state_copy copy;

static void reset(void)
{
    memset(&state, 0, sizeof state);
    memset(&copy, 0, sizeof copy);
}

static bool text_is(uint32_t index, const char *expected)
{
    size_t length = strlen(expected);
    return copy.text_lengths[index] == length && memcmp(copy.texts[index], expected, length) == 0;
}

static void copy_text_of(const char *source, size_t capacity)
{
    reset();
    rc3ds_state_watch_value(&state, "text", RC3DS_STATE_KIND_TEXT, source, capacity);
    rc3ds_state_frame(&state, 0);
    rc3ds_state_read(&state, &copy);
}

static void nothing_is_copied_before_the_first_frame(void)
{
    int32_t score = 7;
    reset();
    rc3ds_state_watch_value(&state, "score", RC3DS_STATE_KIND_I32, &score, 0);
    copy.count = 99;

    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.frame == 0 && copy.count == 0);
}

static void each_frame_copies_every_kind_as_it_is_then(void)
{
    int32_t score = -5;
    uint32_t coins = 4000000000u;
    float speed = 1.5f;
    bool alive = true;
    char scene[] = "title";
    uint32_t speed_bits = 0;
    memcpy(&speed_bits, &speed, sizeof speed_bits);
    reset();
    rc3ds_state_watch_value(&state, "score", RC3DS_STATE_KIND_I32, &score, 0);
    rc3ds_state_watch_value(&state, "coins", RC3DS_STATE_KIND_U32, &coins, 0);
    rc3ds_state_watch_value(&state, "speed", RC3DS_STATE_KIND_F32, &speed, 0);
    rc3ds_state_watch_value(&state, "alive", RC3DS_STATE_KIND_BOOL, &alive, 0);
    rc3ds_state_watch_value(&state, "scene", RC3DS_STATE_KIND_TEXT, scene, sizeof scene);

    rc3ds_state_frame(&state, 0);
    score = 0;
    strcpy(scene, "game");

    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.frame == 0 && copy.count == 5);
    CHECK(strcmp(rc3ds_state_name(&state, 0), "score") == 0);
    CHECK(strcmp(rc3ds_state_name(&state, 4), "scene") == 0);
    CHECK(copy.kinds[0] == RC3DS_STATE_KIND_I32 && copy.numbers[0] == (uint32_t)-5);
    CHECK(copy.kinds[1] == RC3DS_STATE_KIND_U32 && copy.numbers[1] == 4000000000u);
    CHECK(copy.kinds[2] == RC3DS_STATE_KIND_F32 && copy.numbers[2] == speed_bits);
    CHECK(copy.kinds[3] == RC3DS_STATE_KIND_BOOL && copy.numbers[3] == 1);
    CHECK(copy.kinds[4] == RC3DS_STATE_KIND_TEXT && text_is(4, "title"));

    rc3ds_state_frame(&state, 1);

    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.frame == 1 && copy.numbers[0] == 0 && text_is(4, "game"));
}

static void watching_a_name_again_points_it_elsewhere(void)
{
    uint32_t first = 1;
    int32_t second = -2;
    reset();
    rc3ds_state_watch_value(&state, "lives", RC3DS_STATE_KIND_U32, &first, 0);

    CHECK(rc3ds_state_watch_value(&state, "lives", RC3DS_STATE_KIND_I32, &second, 0) ==
          RC3DS_STATE_WATCHED);
    rc3ds_state_frame(&state, 0);

    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.count == 1 && copy.kinds[0] == RC3DS_STATE_KIND_I32);
    CHECK(copy.numbers[0] == (uint32_t)-2);
}

static void names_and_sources_outside_the_rules_are_refused(void)
{
    uint32_t value = 0;
    char longest[RC3DS_STATE_NAME_MAX + 2];
    memset(longest, 'a', sizeof longest);
    longest[RC3DS_STATE_NAME_MAX] = '\0';
    reset();

    CHECK(rc3ds_state_watch_value(&state, longest, RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_WATCHED);
    CHECK(rc3ds_state_watch_value(&state, "player.x-2_B", RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_WATCHED);
    longest[RC3DS_STATE_NAME_MAX] = 'a';
    longest[RC3DS_STATE_NAME_MAX + 1] = '\0';
    CHECK(rc3ds_state_watch_value(&state, longest, RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(rc3ds_state_watch_value(&state, "", RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(rc3ds_state_watch_value(&state, "two words", RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(rc3ds_state_watch_value(&state, NULL, RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(rc3ds_state_watch_value(&state, "score", RC3DS_STATE_KIND_U32, NULL, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(rc3ds_state_watch_value(&state, "score", RC3DS_STATE_KIND_TEXT + 1, &value, 0) ==
          RC3DS_STATE_INVALID);
    CHECK(state.count == 2);
}

static void no_more_values_than_the_limit_are_watched(void)
{
    uint32_t value = 0;
    char name[8];
    reset();
    for (uint32_t index = 0; index < RC3DS_STATE_VALUES; index++) {
        snprintf(name, sizeof name, "v%u", (unsigned)index);
        rc3ds_state_watch_value(&state, name, RC3DS_STATE_KIND_U32, &value, 0);
    }

    CHECK(rc3ds_state_watch_value(&state, "more", RC3DS_STATE_KIND_U32, &value, 0) ==
          RC3DS_STATE_FULL);
    CHECK(rc3ds_state_watch_value(&state, "v0", RC3DS_STATE_KIND_I32, &value, 0) ==
          RC3DS_STATE_WATCHED);
    CHECK(state.count == RC3DS_STATE_VALUES);
}

static void text_ends_at_its_nul_its_capacity_or_the_limit(void)
{
    char long_text[RC3DS_STATE_TEXT_MAX + 10];
    memset(long_text, 'x', sizeof long_text);

    copy_text_of("level 2", 32);
    CHECK(text_is(0, "level 2"));
    copy_text_of("level 2", 5);
    CHECK(text_is(0, "level"));
    copy_text_of(long_text, sizeof long_text);
    CHECK(copy.text_lengths[0] == RC3DS_STATE_TEXT_MAX);
}

static void text_is_kept_as_valid_utf8(void)
{
    char at_limit[RC3DS_STATE_TEXT_MAX + 1];
    memset(at_limit, 'x', sizeof at_limit);
    memcpy(at_limit + RC3DS_STATE_TEXT_MAX - 1, "\xC3\xA9", 2);

    copy_text_of("caf\xC3\xA9 \xE2\x82\xAC \xF0\x9F\x8E\xAE", 32);
    CHECK(text_is(0, "caf\xC3\xA9 \xE2\x82\xAC \xF0\x9F\x8E\xAE"));
    copy_text_of("a\xFF"
                 "b",
                 32);
    CHECK(text_is(0, "a?b"));
    copy_text_of("\xC0\xAF \xED\xA0\x80 \xF4\x90\x80\x80", 32);
    CHECK(text_is(0, "?? ??? ????"));
    copy_text_of("ab\xC3", 32);
    CHECK(text_is(0, "ab?"));
    copy_text_of("ab\xC3\xA9", 3);
    CHECK(text_is(0, "ab"));
    copy_text_of(at_limit, sizeof at_limit);
    CHECK(copy.text_lengths[0] == RC3DS_STATE_TEXT_MAX - 1);
}

static void the_writer_leaves_the_copy_being_read(void)
{
    uint32_t value = 1;
    reset();
    rc3ds_state_watch_value(&state, "value", RC3DS_STATE_KIND_U32, &value, 0);
    rc3ds_state_frame(&state, 0);
    unsigned held = atomic_load(&state.published);
    atomic_store(&state.reading, held);

    for (value = 2; value < 10; value++)
        rc3ds_state_frame(&state, value - 1);

    CHECK(state.copies[held - 1].numbers[0] == 1);
    CHECK(atomic_load(&state.published) != held);
    atomic_store(&state.reading, 0);
    CHECK(rc3ds_state_read(&state, &copy) && copy.numbers[0] == 9 && copy.frame == 8);
}

static uint32_t left;
static uint32_t right;

static int write_frames(void *argument)
{
    (void)argument;
    for (uint32_t frame = 1; frame <= STRESS_FRAMES; frame++) {
        left = frame;
        right = frame;
        rc3ds_state_frame(&state, frame);
    }
    return 0;
}

static void a_state_forgotten_starts_over_empty(void)
{
    int32_t score = 7;
    int32_t lives = 3;
    reset();
    rc3ds_state_watch_value(&state, "score", RC3DS_STATE_KIND_I32, &score, 0);
    rc3ds_state_frame(&state, 0);
    rc3ds_state_frame(&state, 1);

    rc3ds_state_forget(&state);
    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.frame == 0 && copy.count == 0);

    rc3ds_state_watch_value(&state, "lives", RC3DS_STATE_KIND_I32, &lives, 0);
    rc3ds_state_frame(&state, 0);
    CHECK(rc3ds_state_read(&state, &copy));
    CHECK(copy.frame == 0 && copy.count == 1 && copy.numbers[0] == 3);
    CHECK(strcmp(rc3ds_state_name(&state, 0), "lives") == 0);
}

static void a_read_during_frames_never_mixes_two_of_them(void)
{
    thrd_t writer;
    uint32_t last_frame = 0;
    uint32_t mixed = 0;
    uint32_t backwards = 0;
    reset();
    rc3ds_state_watch_value(&state, "left", RC3DS_STATE_KIND_U32, &left, 0);
    rc3ds_state_watch_value(&state, "right", RC3DS_STATE_KIND_U32, &right, 0);

    CHECK(thrd_create(&writer, write_frames, NULL) == thrd_success);
    while (last_frame + 1 < STRESS_FRAMES) {
        if (!rc3ds_state_read(&state, &copy) || copy.count == 0)
            continue;
        mixed += copy.numbers[0] != copy.numbers[1];
        backwards += copy.frame < last_frame;
        last_frame = copy.frame;
    }
    thrd_join(writer, NULL);

    CHECK(mixed == 0 && backwards == 0);
}

int main(void)
{
    RUN(nothing_is_copied_before_the_first_frame);
    RUN(each_frame_copies_every_kind_as_it_is_then);
    RUN(watching_a_name_again_points_it_elsewhere);
    RUN(names_and_sources_outside_the_rules_are_refused);
    RUN(no_more_values_than_the_limit_are_watched);
    RUN(text_ends_at_its_nul_its_capacity_or_the_limit);
    RUN(text_is_kept_as_valid_utf8);
    RUN(the_writer_leaves_the_copy_being_read);
    RUN(a_state_forgotten_starts_over_empty);
    RUN(a_read_during_frames_never_mixes_two_of_them);
    return check_failures == 0 ? 0 : 1;
}
