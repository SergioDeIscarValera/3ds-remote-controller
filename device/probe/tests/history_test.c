#include "check.h"
#include "rc3ds/history.h"

#include <string.h>

#define PAGE RC3DS_HISTORY_PAGE_SIZE
#define MEMORY_PAGES 32u
#define ROOM_PAGES 80u

static _Alignas(4096) uint8_t memory[MEMORY_PAGES * PAGE];
static uint8_t room[ROOM_PAGES * RC3DS_HISTORY_PAGE_ROOM + PAGE];
static rc3ds_history history;

static const rc3ds_memory_map NOTHING = {NULL, 0};

static rc3ds_memory_map all_of_it(void)
{
    static const rc3ds_memory_range all = {memory, sizeof memory};
    return (rc3ds_memory_map){&all, 1};
}

static void start(uint32_t pages)
{
    memset(memory, 0, sizeof memory);
    rc3ds_history_init(&history, room, pages * RC3DS_HISTORY_PAGE_ROOM + PAGE);
}

static void fill(uint32_t page, uint8_t value)
{
    memset(memory + page * PAGE, value, PAGE);
}

static void gives_back_what_the_memory_held(void)
{
    start(ROOM_PAGES);
    fill(3, 7);
    memory[5 * PAGE + 17] = 9;
    const rc3ds_moment *moment = rc3ds_history_keep(&history, 10, all_of_it(), NOTHING);
    CHECK(moment != NULL && moment->frame == 10);

    fill(3, 1);
    fill(4, 2);
    memory[5 * PAGE + 17] = 0;
    rc3ds_history_restore(&history, moment, NOTHING);

    CHECK(memory[3 * PAGE] == 7 && memory[4 * PAGE - 1] == 7);
    CHECK(memory[4 * PAGE] == 0 && memory[5 * PAGE + 17] == 9);
}

static void keeps_only_the_pages_that_changed(void)
{
    start(ROOM_PAGES);
    for (uint32_t page = 0; page < MEMORY_PAGES; page++)
        fill(page, (uint8_t)(page + 1));
    rc3ds_history_keep(&history, 0, all_of_it(), NOTHING);
    uint32_t whole = rc3ds_history_used(&history);
    fill(8, 200);

    rc3ds_history_keep(&history, 1, all_of_it(), NOTHING);

    CHECK(whole == (MEMORY_PAGES + 1) * PAGE);
    CHECK(rc3ds_history_used(&history) == whole + 2 * PAGE);
}

static void zeros_take_no_room(void)
{
    start(ROOM_PAGES);

    rc3ds_history_keep(&history, 0, all_of_it(), NOTHING);

    CHECK(rc3ds_history_used(&history) == PAGE);
}

static void leaves_the_exceptions_as_they_are(void)
{
    const rc3ds_memory_range apart[] = {
        {memory + 100, 50}, {memory + PAGE - 10, 20}, {memory + 4 * PAGE, 2 * PAGE}};
    const rc3ds_memory_map except = {apart, 3};
    start(ROOM_PAGES);
    memset(memory, 1, sizeof memory);
    const rc3ds_moment *moment = rc3ds_history_keep(&history, 0, all_of_it(), except);
    CHECK(rc3ds_history_used(&history) == (MEMORY_PAGES - 2 + 1) * PAGE);
    memset(memory, 2, sizeof memory);

    rc3ds_history_restore(&history, moment, except);

    CHECK(memory[99] == 1 && memory[100] == 2 && memory[149] == 2 && memory[150] == 1);
    CHECK(memory[PAGE - 11] == 1 && memory[PAGE - 10] == 2 && memory[PAGE] == 2);
    CHECK(memory[PAGE + 9] == 2 && memory[PAGE + 10] == 1);
    CHECK(memory[4 * PAGE - 1] == 1 && memory[4 * PAGE] == 2);
    CHECK(memory[6 * PAGE - 1] == 2 && memory[6 * PAGE] == 1);
}

static void takes_ranges_that_start_and_end_within_a_page(void)
{
    const rc3ds_memory_range parts[] = {{memory + 10, 20}, {memory + 2 * PAGE - 5, PAGE + 10}};
    start(ROOM_PAGES);
    memset(memory, 3, sizeof memory);
    const rc3ds_moment *moment =
        rc3ds_history_keep(&history, 0, (rc3ds_memory_map){parts, 2}, NOTHING);
    memset(memory, 4, sizeof memory);

    rc3ds_history_restore(&history, moment, NOTHING);

    CHECK(memory[9] == 4 && memory[10] == 3 && memory[29] == 3 && memory[30] == 4);
    CHECK(memory[2 * PAGE - 6] == 4 && memory[2 * PAGE - 5] == 3);
    CHECK(memory[3 * PAGE + 4] == 3 && memory[3 * PAGE + 5] == 4);
}

static void finds_the_moment_at_or_before_a_frame(void)
{
    start(ROOM_PAGES);
    rc3ds_history_keep(&history, 10, all_of_it(), NOTHING);
    rc3ds_history_keep(&history, 20, all_of_it(), NOTHING);

    CHECK(rc3ds_history_find(&history, 9) == NULL);
    CHECK(rc3ds_history_find(&history, 10)->frame == 10);
    CHECK(rc3ds_history_find(&history, 19)->frame == 10);
    CHECK(rc3ds_history_find(&history, 1000)->frame == 20);
}

static void a_moment_takes_the_place_of_one_of_the_same_frame(void)
{
    start(3 * MEMORY_PAGES);
    fill(0, 1);
    rc3ds_history_keep(&history, 10, all_of_it(), NOTHING);
    rc3ds_history_keep(&history, 20, all_of_it(), NOTHING);
    uint32_t used = rc3ds_history_used(&history);
    fill(0, 2);

    const rc3ds_moment *moment = rc3ds_history_keep(&history, 10, all_of_it(), NOTHING);

    CHECK(history.count == 2 && rc3ds_history_find(&history, 10) == moment);
    CHECK(rc3ds_history_used(&history) == used + PAGE);
    fill(0, 3);
    rc3ds_history_restore(&history, moment, NOTHING);
    CHECK(memory[0] == 2);
    rc3ds_history_restore(&history, rc3ds_history_find(&history, 20), NOTHING);
    CHECK(memory[0] == 1);
}

static void old_moments_make_room_and_the_first_goes_last(void)
{
    start(20);
    for (uint32_t frame = 0; frame < 100; frame++) {
        fill(frame % 4, (uint8_t)(frame + 1));
        CHECK(rc3ds_history_keep(&history, frame, all_of_it(), NOTHING) != NULL);
    }

    CHECK(history.count > 2 && history.count < 20);
    CHECK(history.moments[0]->frame == 0);
    CHECK(history.moments[history.count - 1]->frame == 99);
    rc3ds_history_restore(&history, history.moments[0], NOTHING);
    CHECK(memory[0] == 1 && memory[PAGE] == 0);
}

static void a_long_gap_costs_the_first_moment_instead(void)
{
    start(8);
    for (uint32_t frame = 0; frame < 5000; frame += 500) {
        fill(0, (uint8_t)(frame / 500 + 1));
        rc3ds_history_keep(&history, frame, all_of_it(), NOTHING);
    }

    CHECK(history.count == 4 && history.moments[0]->frame == 3000);
}

static void a_pinned_moment_stays(void)
{
    start(8);
    fill(0, 1);
    rc3ds_history_keep(&history, 0, all_of_it(), NOTHING);
    fill(0, 2);
    rc3ds_history_keep(&history, 1000, all_of_it(), NOTHING)->pinned = true;
    for (uint32_t frame = 2000; frame < 20000; frame += 1000) {
        fill(0, (uint8_t)(frame / 1000 + 1));
        rc3ds_history_keep(&history, frame, all_of_it(), NOTHING);
    }

    CHECK(history.moments[0]->frame == 1000);
}

static void what_does_not_fit_leaves_the_last_moment(void)
{
    start(6);
    fill(0, 1);
    rc3ds_history_keep(&history, 0, all_of_it(), NOTHING);
    fill(0, 2);
    rc3ds_history_keep(&history, 1, all_of_it(), NOTHING);
    memset(memory, 3, sizeof memory);

    CHECK(rc3ds_history_keep(&history, 2, all_of_it(), NOTHING) == NULL);

    CHECK(history.count == 1 && history.moments[0]->frame == 1);
    CHECK(rc3ds_history_used(&history) == 2 * PAGE);
    rc3ds_history_restore(&history, history.moments[0], NOTHING);
    CHECK(memory[0] == 2 && memory[PAGE] == 0);
}

static void a_moment_may_come_between_others(void)
{
    start(8);
    for (uint32_t frame = 0; frame <= 20; frame += 10) {
        fill(0, (uint8_t)(frame + 1));
        rc3ds_history_keep(&history, frame, all_of_it(), NOTHING);
    }
    fill(0, 100);

    rc3ds_moment *between = rc3ds_history_keep(&history, 5, all_of_it(), NOTHING);

    CHECK(history.count == 4 && history.moments[1] == between);
    CHECK(rc3ds_history_find(&history, 9) == between);
    fill(0, 101);
    CHECK(rc3ds_history_keep(&history, 6, all_of_it(), NOTHING) != NULL);
    CHECK(rc3ds_history_find(&history, 5) == between);
    rc3ds_history_restore(&history, between, NOTHING);
    CHECK(memory[0] == 100);
}

static void forgets_from_either_end(void)
{
    start(ROOM_PAGES);
    for (uint32_t frame = 0; frame < 5; frame++)
        rc3ds_history_keep(&history, frame, all_of_it(), NOTHING);

    rc3ds_history_forget_first(&history);
    rc3ds_history_forget_after(&history, 2);
    CHECK(history.count == 2 && history.moments[0]->frame == 1 && history.moments[1]->frame == 2);

    rc3ds_history_forget_all(&history);
    CHECK(history.count == 0 && rc3ds_history_used(&history) == 0);
}

static void a_change_reaches_every_moment(void)
{
    static const uint8_t news[PAGE + 8] = {[0] = 5, [PAGE + 7] = 6};
    start(ROOM_PAGES);
    fill(1, 1);
    rc3ds_history_keep(&history, 0, all_of_it(), NOTHING);
    fill(2, 2);
    rc3ds_history_keep(&history, 1, all_of_it(), NOTHING);

    rc3ds_history_rewrite(&history, memory + 2 * PAGE - 1, news, sizeof news);
    rc3ds_history_rewrite(&history, memory + PAGE, NULL, 4);

    rc3ds_history_restore(&history, history.moments[0], NOTHING);
    CHECK(memory[PAGE + 3] == 0 && memory[PAGE + 4] == 1);
    CHECK(memory[2 * PAGE - 1] == 5 && memory[2 * PAGE] == 0 && memory[3 * PAGE + 6] == 6);
    rc3ds_history_restore(&history, history.moments[1], NOTHING);
    CHECK(memory[2 * PAGE - 1] == 5 && memory[2 * PAGE] == 0 && memory[3 * PAGE + 6] == 6);
    CHECK(memory[3 * PAGE + 7] == 0 && memory[3 * PAGE - 1] == 0);
}

static void a_change_that_does_not_fit_costs_the_oldest_moments(void)
{
    static const uint8_t one[1] = {1};
    start(7);
    for (uint32_t frame = 0; frame < 3; frame++) {
        fill(0, (uint8_t)(frame + 1));
        rc3ds_history_keep(&history, frame, all_of_it(), NOTHING);
    }

    rc3ds_history_rewrite(&history, memory + 9 * PAGE, one, 1);

    CHECK(history.count == 2 && history.moments[0]->frame == 1);
    fill(9, 0);
    rc3ds_history_restore(&history, history.moments[0], NOTHING);
    CHECK(memory[9 * PAGE] == 1 && memory[9 * PAGE + 1] == 0 && memory[0] == 2);
}

static uint32_t next_random(void)
{
    static uint32_t state = 0x1234567u;
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state;
}

/* Every moment left gives back what a whole copy taken at the same time holds. */
static void moments_agree_with_whole_copies(void)
{
    static uint8_t copies[RC3DS_HISTORY_MOMENTS * 8][sizeof memory];
    const rc3ds_memory_range parts[] = {
        {memory + 40, 5 * PAGE}, {memory + 7 * PAGE, 9 * PAGE + 77}, {memory + 20 * PAGE, PAGE}};
    const rc3ds_memory_range apart[] = {{memory + 3 * PAGE - 9, 300}, {memory + 9 * PAGE, PAGE}};
    const rc3ds_memory_map kept = {parts, 3};
    const rc3ds_memory_map except = {apart, 2};
    uint32_t frames = sizeof copies / sizeof copies[0];
    start(ROOM_PAGES);

    for (uint32_t frame = 0; frame < frames; frame++) {
        for (uint32_t write = next_random() % 6; write > 0; write--)
            memset(memory + next_random() % (sizeof memory - 600), (int)(next_random() % 3),
                   next_random() % 600);
        uint8_t change[80];
        memset(change, (int)(next_random() % 256), sizeof change);
        uint32_t at = next_random() % (uint32_t)(sizeof memory - sizeof change);
        if (frame % 7 == 3) {
            rc3ds_history_rewrite(&history, memory + at, change, sizeof change);
            memcpy(memory + at, change, sizeof change);
            for (uint32_t each = 0; each < frame; each++)
                memcpy(copies[each] + at, change, sizeof change);
        }
        CHECK(rc3ds_history_keep(&history, frame, kept, except) != NULL);
        memcpy(copies[frame], memory, sizeof memory);
    }

    CHECK(history.count > 4);
    for (uint32_t index = 0; index < history.count; index++) {
        const rc3ds_moment *moment = history.moments[index];
        static uint8_t expected[sizeof memory];
        memset(memory, 0xA5, sizeof memory);
        memset(expected, 0xA5, sizeof expected);
        for (uint32_t part = 0; part < 3; part++) {
            size_t offset = (size_t)(parts[part].start - memory);
            memcpy(expected + offset, copies[moment->frame] + offset, parts[part].size);
        }
        for (uint32_t part = 0; part < 2; part++)
            memset(expected + (apart[part].start - memory), 0xA5, apart[part].size);
        rc3ds_history_restore(&history, moment, except);
        CHECK(memcmp(memory, expected, sizeof memory) == 0);
    }
    rc3ds_history_forget_all(&history);
    CHECK(rc3ds_history_used(&history) == 0);
}

int main(void)
{
    RUN(gives_back_what_the_memory_held);
    RUN(keeps_only_the_pages_that_changed);
    RUN(zeros_take_no_room);
    RUN(leaves_the_exceptions_as_they_are);
    RUN(takes_ranges_that_start_and_end_within_a_page);
    RUN(finds_the_moment_at_or_before_a_frame);
    RUN(a_moment_takes_the_place_of_one_of_the_same_frame);
    RUN(old_moments_make_room_and_the_first_goes_last);
    RUN(a_long_gap_costs_the_first_moment_instead);
    RUN(a_pinned_moment_stays);
    RUN(what_does_not_fit_leaves_the_last_moment);
    RUN(a_moment_may_come_between_others);
    RUN(forgets_from_either_end);
    RUN(a_change_reaches_every_moment);
    RUN(a_change_that_does_not_fit_costs_the_oldest_moments);
    RUN(moments_agree_with_whole_copies);
    return check_failures != 0;
}
