#include "check.h"
#include "rc3ds/log.h"

#include <string.h>

static rc3ds_log ring;
static uint8_t out[RC3DS_LOG_CAPACITY];

static void write_text(const char *text)
{
    rc3ds_log_write(&ring, (const uint8_t *)text, strlen(text));
}

static void reads_back_what_was_written_from_any_cursor(void)
{
    uint32_t start = 99;
    rc3ds_log_init(&ring);
    write_text("hello ");
    write_text("world\n");

    size_t length = rc3ds_log_read(&ring, 0, out, sizeof out, &start);
    CHECK(start == 0 && length == 12 && memcmp(out, "hello world\n", 12) == 0);

    length = rc3ds_log_read(&ring, 6, out, sizeof out, &start);
    CHECK(start == 6 && length == 6 && memcmp(out, "world\n", 6) == 0);

    length = rc3ds_log_read(&ring, 12, out, sizeof out, &start);
    CHECK(start == 12 && length == 0);
    CHECK(rc3ds_log_end(&ring) == 12);
}

static void a_read_stops_at_its_capacity(void)
{
    uint32_t start = 0;
    rc3ds_log_init(&ring);
    write_text("abcdef");

    size_t length = rc3ds_log_read(&ring, 1, out, 3, &start);

    CHECK(start == 1 && length == 3 && memcmp(out, "bcd", 3) == 0);
}

static void overwritten_bytes_are_skipped_and_the_rest_wraps_around(void)
{
    static uint8_t block[RC3DS_LOG_CAPACITY];
    uint32_t start = 0;
    rc3ds_log_init(&ring);
    memset(block, 'a', sizeof block);
    rc3ds_log_write(&ring, block, sizeof block);
    write_text("tail");

    size_t length = rc3ds_log_read(&ring, 0, out, sizeof out, &start);

    CHECK(start == 4);
    CHECK(length == RC3DS_LOG_CAPACITY);
    CHECK(memcmp(out + length - 4, "tail", 4) == 0);
    CHECK(out[0] == 'a');
}

static void a_write_larger_than_the_ring_keeps_its_end(void)
{
    static uint8_t block[RC3DS_LOG_CAPACITY + 10];
    uint32_t start = 0;
    rc3ds_log_init(&ring);
    memset(block, 'x', sizeof block);
    memcpy(block + sizeof block - 3, "end", 3);
    rc3ds_log_write(&ring, block, sizeof block);

    size_t length = rc3ds_log_read(&ring, 0, out, sizeof out, &start);

    CHECK(rc3ds_log_end(&ring) == sizeof block);
    CHECK(start == 10 && length == RC3DS_LOG_CAPACITY);
    CHECK(memcmp(out + length - 3, "end", 3) == 0);
}

static void a_cursor_from_an_earlier_run_starts_over(void)
{
    uint32_t start = 99;
    rc3ds_log_init(&ring);
    write_text("new run\n");

    size_t length = rc3ds_log_read(&ring, 5000, out, sizeof out, &start);

    CHECK(start == 0 && length == 8 && memcmp(out, "new run\n", 8) == 0);
}

int main(void)
{
    RUN(reads_back_what_was_written_from_any_cursor);
    RUN(a_read_stops_at_its_capacity);
    RUN(overwritten_bytes_are_skipped_and_the_rest_wraps_around);
    RUN(a_write_larger_than_the_ring_keeps_its_end);
    RUN(a_cursor_from_an_earlier_run_starts_over);
    return check_failures == 0 ? 0 : 1;
}
