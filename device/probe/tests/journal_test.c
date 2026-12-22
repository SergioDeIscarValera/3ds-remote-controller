#include "check.h"
#include "rc3ds/journal.h"

#define CAPACITY 64u

static uint32_t words[CAPACITY];
static rc3ds_journal journal;

static const rc3ds_pad PRESSED = {
    .held = 0x80000001u, .touch_x = 319, .touch_y = 239, .circle_x = -150, .circle_y = 7};

static bool reads_tick(uint64_t expected)
{
    uint64_t tick = 0;
    return rc3ds_journal_read_tick(&journal, &tick) && tick == expected;
}

static bool reads_pad(const rc3ds_pad *expected)
{
    rc3ds_pad pad = {0};
    return rc3ds_journal_read_pad(&journal, &pad) && pad.held == expected->held &&
           pad.touch_x == expected->touch_x && pad.touch_y == expected->touch_y &&
           pad.circle_x == expected->circle_x && pad.circle_y == expected->circle_y;
}

static bool reads_frame(uint32_t expected)
{
    uint32_t frame = 0;
    return rc3ds_journal_read_frame(&journal, &frame) && frame == expected;
}

static void gives_back_what_was_written(void)
{
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_place start = rc3ds_journal_end(&journal);
    rc3ds_journal_write_frame(&journal, 7);
    rc3ds_journal_write_tick(&journal, 0x1234567890ABCDEFu);
    rc3ds_journal_write_tick(&journal, 0x1234567890ABCDF0u);
    rc3ds_journal_write_pad(&journal, &PRESSED);
    rc3ds_journal_write_pad(&journal, &PRESSED);

    rc3ds_journal_go_to(&journal, &start);

    CHECK(reads_frame(7));
    CHECK(reads_tick(0x1234567890ABCDEFu) && reads_tick(0x1234567890ABCDF0u));
    CHECK(reads_pad(&PRESSED) && reads_pad(&PRESSED));
    CHECK(!reads_frame(8));
}

static void tells_when_something_else_comes_next(void)
{
    uint64_t tick = 0;
    rc3ds_pad pad;
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_place start = rc3ds_journal_end(&journal);
    rc3ds_journal_write_tick(&journal, 5);
    rc3ds_journal_write_frame(&journal, 1);
    rc3ds_journal_go_to(&journal, &start);

    CHECK(!rc3ds_journal_read_pad(&journal, &pad));
    CHECK(reads_tick(5));
    CHECK(!rc3ds_journal_read_tick(&journal, &tick) && !rc3ds_journal_read_pad(&journal, &pad));
    CHECK(reads_frame(1));
}

static void goes_past_the_rest_of_a_frame(void)
{
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_place start = rc3ds_journal_end(&journal);
    rc3ds_journal_write_frame(&journal, 1);
    rc3ds_journal_write_tick(&journal, 100);
    rc3ds_journal_write_pad(&journal, &PRESSED);
    rc3ds_journal_write_frame(&journal, 2);
    rc3ds_journal_write_tick(&journal, 200);
    rc3ds_journal_write_pad(&journal, &PRESSED);
    rc3ds_journal_go_to(&journal, &start);

    CHECK(reads_frame(1) && reads_frame(2));
    CHECK(reads_tick(200) && reads_pad(&PRESSED));
}

static void starts_from_any_place(void)
{
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_write_tick(&journal, 1u << 30);
    rc3ds_journal_write_pad(&journal, &PRESSED);
    rc3ds_journal_place later = rc3ds_journal_end(&journal);
    rc3ds_journal_write_tick(&journal, (1u << 30) + 3);
    rc3ds_journal_write_pad(&journal, &PRESSED);

    rc3ds_journal_go_to(&journal, &later);

    CHECK(reads_tick((1u << 30) + 3) && reads_pad(&PRESSED));
    CHECK(rc3ds_journal_here(&journal).position == rc3ds_journal_end(&journal).position);
}

static void a_cut_goes_on_from_where_it_was_read(void)
{
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_place start = rc3ds_journal_end(&journal);
    for (uint32_t frame = 0; frame < 5; frame++)
        rc3ds_journal_write_frame(&journal, frame);
    rc3ds_journal_go_to(&journal, &start);
    CHECK(reads_frame(0) && reads_frame(1));

    rc3ds_journal_cut(&journal);
    rc3ds_journal_write_frame(&journal, 9);

    rc3ds_journal_go_to(&journal, &start);
    CHECK(reads_frame(0) && reads_frame(1) && reads_frame(9) && !reads_frame(2));
}

static void forgets_the_oldest_words(void)
{
    rc3ds_journal_init(&journal, words, CAPACITY);
    rc3ds_journal_place start = rc3ds_journal_end(&journal);
    for (uint32_t frame = 0; frame < CAPACITY; frame++)
        rc3ds_journal_write_frame(&journal, frame);
    CHECK(rc3ds_journal_reaches(&journal, &start));

    rc3ds_journal_write_frame(&journal, CAPACITY);

    CHECK(!rc3ds_journal_reaches(&journal, &start));
    start.position++;
    CHECK(rc3ds_journal_reaches(&journal, &start));
    rc3ds_journal_go_to(&journal, &start);
    for (uint32_t frame = 1; frame <= CAPACITY; frame++)
        CHECK(reads_frame(frame));
}

int main(void)
{
    RUN(gives_back_what_was_written);
    RUN(tells_when_something_else_comes_next);
    RUN(goes_past_the_rest_of_a_frame);
    RUN(starts_from_any_place);
    RUN(a_cut_goes_on_from_where_it_was_read);
    RUN(forgets_the_oldest_words);
    return check_failures != 0;
}
