#include "check.h"
#include "rc3ds/cache_lines.h"

#include <string.h>

#define WORDS 1024u
#define POWERS 64u
#define FARTHEST 16u
#define SIGN 0x80000000u

static uint32_t lines[WORDS];
static uint32_t other[WORDS];

/* What games have in their memory: nothing, small numbers, anything. */
typedef enum { ZEROS, COUNTS, NOISE, KINDS } kind;

static uint32_t noise(void)
{
    static uint32_t last = 2463534242u;
    last ^= last << 13;
    last ^= last >> 17;
    last ^= last << 5;
    return last;
}

static void fill(kind wanted)
{
    for (uint32_t word = 0; word < WORDS; word++)
        lines[word] = wanted == ZEROS ? 0 : wanted == COUNTS ? noise() % 100 : noise();
}

static uint32_t power(uint32_t index)
{
    uint32_t value = 1u << index % 32;
    return index < 32 ? value : 0u - value;
}

static void any_bit_shows(void)
{
    fill(NOISE);
    uint64_t before = rc3ds_lines_digest(lines, sizeof lines);
    for (uint32_t bit = 0; bit < WORDS * 32; bit++) {
        lines[bit / 32] ^= 1u << bit % 32;
        CHECK(rc3ds_lines_digest(lines, sizeof lines) != before);
        lines[bit / 32] ^= 1u << bit % 32;
    }
}

/* One field that grows as another shrinks, by each power of two. The last words keep
   the least of a change. */
static void two_changes_never_cancel_out(void)
{
    uint32_t misses = 0;
    for (kind each = 0; each < KINDS; each++) {
        fill(each);
        uint64_t before = rc3ds_lines_digest(lines, sizeof lines);
        for (uint32_t pair = 0; pair < POWERS * POWERS * FARTHEST; pair++) {
            uint32_t *second = &lines[WORDS - 1 - pair % 5];
            uint32_t *first = second - 1 - pair / (POWERS * POWERS);
            *first += power(pair % POWERS);
            *second += power(pair / POWERS % POWERS);
            misses += rc3ds_lines_digest(lines, sizeof lines) == before;
            *first -= power(pair % POWERS);
            *second -= power(pair / POWERS % POWERS);
        }
    }
    CHECK(misses == 0);
}

/* The signs of a vector, the counters of an array of structures. */
static void the_same_change_at_even_distances_shows(void)
{
    uint32_t misses = 0;
    for (kind each = 0; each < KINDS; each++) {
        fill(each);
        uint64_t before = rc3ds_lines_digest(lines, sizeof lines);
        for (uint32_t stride = 1; stride <= 256; stride++) {
            for (uint32_t way = 0; way < 3; way++) {
                memcpy(other, lines, sizeof lines);
                for (uint32_t word = 0, count = 0; word < WORDS; word += stride, count++)
                    other[word] += way == 0 ? SIGN : way == 1 || count % 2 == 0 ? 1u : 0u - 1u;
                misses += rc3ds_lines_digest(other, sizeof other) == before;
            }
        }
    }
    CHECK(misses == 0);
}

static void what_moves_shows(void)
{
    uint32_t misses = 0;
    fill(NOISE);
    uint64_t before = rc3ds_lines_digest(lines, sizeof lines);
    for (uint32_t by = 1; by <= 256; by++) {
        memcpy(other, lines, sizeof lines);
        memmove(other + by, lines, sizeof lines / 2);
        misses += rc3ds_lines_digest(other, sizeof other) == before;
    }
    CHECK(misses == 0);
}

static void a_copy_holds_the_same(void)
{
    fill(NOISE);
    memset(other, 0, sizeof other);
    rc3ds_lines_copy(other, lines, sizeof lines);
    CHECK(memcmp(other, lines, sizeof lines) == 0);
    CHECK(rc3ds_lines_digest(other, sizeof other) == rc3ds_lines_digest(lines, sizeof lines));
}

int main(void)
{
    RUN(any_bit_shows);
    RUN(two_changes_never_cancel_out);
    RUN(the_same_change_at_even_distances_shows);
    RUN(what_moves_shows);
    RUN(a_copy_holds_the_same);
    return check_failures != 0;
}
