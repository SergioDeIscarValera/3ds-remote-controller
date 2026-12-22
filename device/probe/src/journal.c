#include "rc3ds/journal.h"

#define KIND_SHIFT 28u
#define VALUE_MASK ((1u << KIND_SHIFT) - 1u)

/* The top bits of the first word of an entry; the rest is its value, if it has one. */
enum { FRAME, TICK_LATER, TICK, SAME_PAD, PAD };

void rc3ds_journal_init(rc3ds_journal *journal, uint32_t *words, uint32_t capacity)
{
    *journal = (rc3ds_journal){.words = words, .capacity = capacity};
}

static void write_word(rc3ds_journal *journal, uint32_t word)
{
    journal->words[journal->written++ % journal->capacity] = word;
}

static uint32_t read_word(rc3ds_journal *journal)
{
    return journal->words[journal->read++ % journal->capacity];
}

static void write_entry(rc3ds_journal *journal, uint32_t kind, uint32_t value)
{
    write_word(journal, kind << KIND_SHIFT | (value & VALUE_MASK));
}

static bool next_is(const rc3ds_journal *journal, uint32_t kind)
{
    return journal->read != journal->written &&
           journal->words[journal->read % journal->capacity] >> KIND_SHIFT == kind;
}

void rc3ds_journal_write_frame(rc3ds_journal *journal, uint32_t frame)
{
    write_entry(journal, FRAME, frame);
}

void rc3ds_journal_write_tick(rc3ds_journal *journal, uint64_t tick)
{
    uint64_t later = tick - journal->tick;
    if (later <= VALUE_MASK) {
        write_entry(journal, TICK_LATER, (uint32_t)later);
    } else {
        write_entry(journal, TICK, 0);
        write_word(journal, (uint32_t)tick);
        write_word(journal, (uint32_t)(tick >> 32));
    }
    journal->tick = tick;
}

static uint32_t pair(uint16_t low, uint16_t high)
{
    return low | (uint32_t)high << 16;
}

static bool same_pad(const rc3ds_pad *left, const rc3ds_pad *right)
{
    return left->held == right->held && left->touch_x == right->touch_x &&
           left->touch_y == right->touch_y && left->circle_x == right->circle_x &&
           left->circle_y == right->circle_y;
}

void rc3ds_journal_write_pad(rc3ds_journal *journal, const rc3ds_pad *pad)
{
    if (same_pad(pad, &journal->pad)) {
        write_entry(journal, SAME_PAD, 0);
        return;
    }
    write_entry(journal, PAD, 0);
    write_word(journal, pad->held);
    write_word(journal, pair(pad->touch_x, pad->touch_y));
    write_word(journal, pair((uint16_t)pad->circle_x, (uint16_t)pad->circle_y));
    journal->pad = *pad;
}

rc3ds_journal_place rc3ds_journal_end(const rc3ds_journal *journal)
{
    return (rc3ds_journal_place){
        .position = journal->written, .tick = journal->tick, .pad = journal->pad};
}

bool rc3ds_journal_reaches(const rc3ds_journal *journal, const rc3ds_journal_place *place)
{
    return journal->written - place->position <= journal->capacity;
}

void rc3ds_journal_go_to(rc3ds_journal *journal, const rc3ds_journal_place *place)
{
    journal->read = place->position;
    journal->tick = place->tick;
    journal->pad = place->pad;
}

rc3ds_journal_place rc3ds_journal_here(const rc3ds_journal *journal)
{
    return (rc3ds_journal_place){
        .position = journal->read, .tick = journal->tick, .pad = journal->pad};
}

bool rc3ds_journal_read_tick(rc3ds_journal *journal, uint64_t *tick)
{
    if (next_is(journal, TICK_LATER)) {
        journal->tick += read_word(journal) & VALUE_MASK;
    } else if (next_is(journal, TICK)) {
        read_word(journal);
        uint32_t low = read_word(journal);
        journal->tick = low | (uint64_t)read_word(journal) << 32;
    } else {
        return false;
    }
    *tick = journal->tick;
    return true;
}

bool rc3ds_journal_read_pad(rc3ds_journal *journal, rc3ds_pad *pad)
{
    if (next_is(journal, PAD)) {
        read_word(journal);
        journal->pad.held = read_word(journal);
        uint32_t touch = read_word(journal);
        uint32_t circle = read_word(journal);
        journal->pad.touch_x = (uint16_t)touch;
        journal->pad.touch_y = (uint16_t)(touch >> 16);
        journal->pad.circle_x = (int16_t)(uint16_t)circle;
        journal->pad.circle_y = (int16_t)(uint16_t)(circle >> 16);
    } else if (next_is(journal, SAME_PAD)) {
        read_word(journal);
    } else {
        return false;
    }
    *pad = journal->pad;
    return true;
}

bool rc3ds_journal_read_frame(rc3ds_journal *journal, uint32_t *frame)
{
    uint64_t tick;
    rc3ds_pad pad;
    while (rc3ds_journal_read_tick(journal, &tick) || rc3ds_journal_read_pad(journal, &pad))
        ;
    if (!next_is(journal, FRAME))
        return false;
    *frame = read_word(journal) & VALUE_MASK;
    return true;
}

void rc3ds_journal_cut(rc3ds_journal *journal)
{
    journal->written = journal->read;
}
