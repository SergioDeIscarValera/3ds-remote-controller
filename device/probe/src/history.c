#include "rc3ds/history.h"

#include "rc3ds/cache_lines.h"

#include <string.h>

#define PAGE_SIZE RC3DS_HISTORY_PAGE_SIZE
#define REFERENCES_PER_TABLE (PAGE_SIZE / (uint32_t)sizeof(uint16_t))
#define HIGHEST_PAGE_COUNT 0xFFF0u
#define LONGEST_GAP 600u

enum { ZEROS = 0xFFFE, LEFT_OUT = 0xFFFF };

static const _Alignas(uint64_t) uint8_t zeros[PAGE_SIZE];

/* The part of a range that lies in one page of the memory. */
typedef struct {
    uint8_t *start;
    uint32_t size;
} block;

typedef struct {
    const rc3ds_memory_range *ranges;
    uint32_t count;
    uint32_t range;
    uint32_t offset;
    uint32_t index;
} block_walk;

static uint32_t offset_in_page(const uint8_t *address)
{
    return (uint32_t)((uintptr_t)address % PAGE_SIZE);
}

static uint32_t blocks_of(const rc3ds_memory_range *range)
{
    return (offset_in_page(range->start) + range->size + PAGE_SIZE - 1) / PAGE_SIZE;
}

static bool block_here(const block_walk *walk, block *out)
{
    if (walk->range >= walk->count)
        return false;
    const rc3ds_memory_range *range = &walk->ranges[walk->range];
    out->start = range->start + walk->offset;
    uint32_t left = range->size - walk->offset;
    uint32_t in_page = PAGE_SIZE - offset_in_page(out->start);
    out->size = left < in_page ? left : in_page;
    return true;
}

static void go_past(block_walk *walk, const block *passed)
{
    walk->index++;
    walk->offset += passed->size;
    if (walk->offset == walk->ranges[walk->range].size) {
        walk->range++;
        walk->offset = 0;
    }
}

static uint8_t *page_at(const rc3ds_history *history, uint32_t page)
{
    return history->pages + (size_t)page * PAGE_SIZE;
}

static uint16_t *reference_at(const rc3ds_history *history, const rc3ds_moment *moment,
                              uint32_t index)
{
    uint8_t *table = page_at(history, moment->tables[index / REFERENCES_PER_TABLE]);
    return (uint16_t *)(void *)table + index % REFERENCES_PER_TABLE;
}

static bool take_page(rc3ds_history *history, uint16_t *page)
{
    if (history->spare_count == 0)
        return false;
    *page = history->spare[--history->spare_count];
    history->uses[*page] = 1;
    return true;
}

static void let_go(rc3ds_history *history, uint16_t page)
{
    if (page >= HIGHEST_PAGE_COUNT || --history->uses[page] > 0)
        return;
    history->spare[history->spare_count++] = page;
}

static void empty_moment(rc3ds_history *history, rc3ds_moment *moment)
{
    for (uint32_t index = 0; index < moment->page_count; index++)
        let_go(history, *reference_at(history, moment, index));
    uint32_t tables = (moment->page_count + REFERENCES_PER_TABLE - 1) / REFERENCES_PER_TABLE;
    for (uint32_t table = 0; table < tables; table++)
        let_go(history, moment->tables[table]);
    moment->page_count = 0;
}

static void forget(rc3ds_history *history, uint32_t position)
{
    rc3ds_moment *gone = history->moments[position];
    empty_moment(history, gone);
    history->count--;
    memmove(&history->moments[position], &history->moments[position + 1],
            (history->count - position) * sizeof(rc3ds_moment *));
    history->moments[history->count] = gone;
}

void rc3ds_history_init(rc3ds_history *history, uint8_t *room, uint32_t size)
{
    uint32_t to_boundary = (PAGE_SIZE - offset_in_page(room)) % PAGE_SIZE;
    uint32_t usable = size > to_boundary ? size - to_boundary : 0;
    uint32_t count = usable / RC3DS_HISTORY_PAGE_ROOM;
    if (count > HIGHEST_PAGE_COUNT)
        count = HIGHEST_PAGE_COUNT;
    history->pages = room + to_boundary;
    history->digests = (uint64_t *)(void *)page_at(history, count);
    history->digest_of_zeros = rc3ds_lines_digest(zeros, PAGE_SIZE);
    history->uses = (uint16_t *)(void *)(history->digests + count);
    history->spare = history->uses + count;
    history->page_count = count;
    history->spare_count = count;
    for (uint32_t page = 0; page < count; page++)
        history->spare[page] = (uint16_t)(count - 1 - page);
    history->count = 0;
    for (uint32_t index = 0; index < RC3DS_HISTORY_MOMENTS; index++) {
        history->pool[index].page_count = 0;
        history->moments[index] = &history->pool[index];
    }
}

/* Forgets the moment that is missed least: the one whose neighbours lie closest for its
   age. The first goes instead when only a long replay could stand in for any other, or
   none is left between it and the last. */
static bool make_room(rc3ds_history *history, const rc3ds_moment *needed)
{
    uint32_t chosen = history->count;
    uint64_t chosen_gap = 0;
    uint64_t chosen_age = 1;

    if (history->count < 2)
        return false;
    uint32_t last = history->moments[history->count - 1]->frame;
    for (uint32_t index = 1; index + 1 < history->count; index++) {
        const rc3ds_moment *moment = history->moments[index];
        uint64_t gap = history->moments[index + 1]->frame - history->moments[index - 1]->frame;
        uint64_t age = last - moment->frame;
        if (moment->pinned || moment == needed || gap > LONGEST_GAP)
            continue;
        if (chosen == history->count || gap * chosen_age < chosen_gap * age) {
            chosen = index;
            chosen_gap = gap;
            chosen_age = age;
        }
    }
    for (uint32_t index = 0; chosen == history->count && index + 1 < history->count; index++) {
        const rc3ds_moment *moment = history->moments[index];
        if (!moment->pinned && moment != needed)
            chosen = index;
    }
    if (chosen == history->count)
        return false;
    forget(history, chosen);
    return true;
}

static bool take_page_or_make_room(rc3ds_history *history, const rc3ds_moment *needed,
                                   uint16_t *page)
{
    while (!take_page(history, page)) {
        if (!make_room(history, needed))
            return false;
    }
    return true;
}

static bool is_whole(const block *piece)
{
    return piece->size == PAGE_SIZE;
}

/* Tells what a block of the memory holds. The digest is only that of a whole page. */
typedef struct {
    block piece;
    uint64_t digest;
} content;

static content read_block(const block *piece)
{
    return (content){*piece, is_whole(piece) ? rc3ds_lines_digest(piece->start, PAGE_SIZE) : 0};
}

static const uint8_t *kept_bytes(const rc3ds_history *history, uint16_t reference)
{
    return reference == ZEROS ? zeros : page_at(history, reference);
}

static bool holds(const rc3ds_history *history, const content *now, uint16_t reference)
{
    if (!is_whole(&now->piece))
        return memcmp(now->piece.start, kept_bytes(history, reference), now->piece.size) == 0;
    return now->digest ==
           (reference == ZEROS ? history->digest_of_zeros : history->digests[reference]);
}

static void copy(uint8_t *to, const uint8_t *from, uint32_t size)
{
    if (size == PAGE_SIZE)
        rc3ds_lines_copy(to, from, PAGE_SIZE);
    else
        memcpy(to, from, size);
}

/* The first range of the map that ends after the address. */
static uint32_t first_after(rc3ds_memory_map map, const uint8_t *address)
{
    uint32_t low = 0;
    uint32_t high = map.count;
    while (low < high) {
        uint32_t middle = low + (high - low) / 2;
        if (map.ranges[middle].start + map.ranges[middle].size > address)
            high = middle;
        else
            low = middle + 1;
    }
    return low;
}

static bool lies_in(rc3ds_memory_map map, const block *piece)
{
    uint32_t index = first_after(map, piece->start);
    if (index == map.count)
        return false;
    const rc3ds_memory_range *range = &map.ranges[index];
    return range->start <= piece->start && range->start + range->size >= piece->start + piece->size;
}

/* What the moment before keeps for the same piece of memory, or LEFT_OUT. */
static uint16_t kept_before(const rc3ds_history *history, const rc3ds_moment *before,
                            block_walk *walk, const block *piece)
{
    block kept;
    while (before != NULL && block_here(walk, &kept) && kept.start <= piece->start) {
        uint16_t reference = *reference_at(history, before, walk->index);
        go_past(walk, &kept);
        if (kept.start == piece->start && kept.size == piece->size)
            return reference;
    }
    return LEFT_OUT;
}

static bool keep_block(rc3ds_history *history, const rc3ds_moment *before, const block *piece,
                       uint16_t old, uint16_t *kept)
{
    content now = read_block(piece);
    if (old < HIGHEST_PAGE_COUNT && holds(history, &now, old)) {
        history->uses[old]++;
        *kept = old;
        return true;
    }
    if (holds(history, &now, ZEROS)) {
        *kept = ZEROS;
        return true;
    }
    if (!take_page_or_make_room(history, before, kept))
        return false;
    history->digests[*kept] = now.digest;
    copy(page_at(history, *kept), piece->start, piece->size);
    return true;
}

static bool add_reference(rc3ds_history *history, const rc3ds_moment *before, rc3ds_moment *moment,
                          uint16_t reference)
{
    uint32_t table = moment->page_count / REFERENCES_PER_TABLE;
    if (moment->page_count % REFERENCES_PER_TABLE == 0 &&
        (table == RC3DS_HISTORY_TABLES ||
         !take_page_or_make_room(history, before, &moment->tables[table])))
        return false;
    *reference_at(history, moment, moment->page_count) = reference;
    moment->page_count++;
    return true;
}

rc3ds_moment *rc3ds_history_find(const rc3ds_history *history, uint32_t frame)
{
    for (uint32_t index = history->count; index > 0; index--) {
        if (history->moments[index - 1]->frame <= frame)
            return history->moments[index - 1];
    }
    return NULL;
}

/* Puts a moment among the others by its frame, in place of one of the same frame. Those
   forgotten to make room for it lie before it among the free ones. */
static void put_in_order(rc3ds_history *history, rc3ds_moment *moment)
{
    uint32_t place = history->count;
    while (history->moments[place] != moment)
        place++;
    history->moments[place] = history->moments[history->count];
    place = history->count++;
    for (; place > 0 && history->moments[place - 1]->frame > moment->frame; place--)
        history->moments[place] = history->moments[place - 1];
    history->moments[place] = moment;
    if (place > 0 && history->moments[place - 1]->frame == moment->frame)
        forget(history, place - 1);
}

rc3ds_moment *rc3ds_history_keep(rc3ds_history *history, uint32_t frame, rc3ds_memory_map memory,
                                 rc3ds_memory_map except)
{
    if (memory.count > RC3DS_HISTORY_RANGES)
        return NULL;
    const rc3ds_moment *before = rc3ds_history_find(history, frame);
    if (history->count == RC3DS_HISTORY_MOMENTS && !make_room(history, before))
        return NULL;
    rc3ds_moment *moment = history->moments[history->count];
    block_walk walk = {.ranges = memory.ranges, .count = memory.count};
    block_walk walk_before = {0};
    if (before != NULL)
        walk_before = (block_walk){.ranges = before->ranges, .count = before->range_count};
    bool fits = true;
    block piece;
    while (fits && block_here(&walk, &piece)) {
        uint16_t kept = LEFT_OUT;
        uint16_t old = kept_before(history, before, &walk_before, &piece);
        if (!lies_in(except, &piece))
            fits = keep_block(history, before, &piece, old, &kept);
        if (fits && !add_reference(history, before, moment, kept)) {
            let_go(history, kept);
            fits = false;
        }
        go_past(&walk, &piece);
    }
    if (!fits) {
        empty_moment(history, moment);
        return NULL;
    }
    moment->frame = frame;
    moment->pinned = false;
    moment->range_count = memory.count;
    memcpy(moment->ranges, memory.ranges, memory.count * sizeof *memory.ranges);
    put_in_order(history, moment);
    return moment;
}

/* Puts back what lies between the exceptions. */
static void put_back_around(const block *piece, const uint8_t *kept, rc3ds_memory_map except)
{
    uint8_t *end = piece->start + piece->size;
    uint8_t *at = piece->start;
    for (uint32_t index = first_after(except, at); at < end; index++) {
        uint8_t *stop = end;
        uint8_t *next = end;
        if (index < except.count && except.ranges[index].start < end) {
            stop = except.ranges[index].start;
            next = stop + except.ranges[index].size;
        }
        if (stop > at)
            copy(at, kept + (at - piece->start), (uint32_t)(stop - at));
        at = next;
    }
}

void rc3ds_history_restore(const rc3ds_history *history, const rc3ds_moment *moment,
                           rc3ds_memory_map except)
{
    block_walk walk = {.ranges = moment->ranges, .count = moment->range_count};
    block piece;
    while (block_here(&walk, &piece)) {
        uint16_t reference = *reference_at(history, moment, walk.index);
        go_past(&walk, &piece);
        if (reference == LEFT_OUT)
            continue;
        content now = read_block(&piece);
        if (!holds(history, &now, reference))
            put_back_around(&piece, kept_bytes(history, reference), except);
    }
}

/* Where the moment keeps the block at an address. */
static bool find_block(const rc3ds_moment *moment, const uint8_t *address, block *found,
                       uint32_t *index)
{
    uint32_t before = 0;
    for (uint32_t each = 0; each < moment->range_count; each++) {
        const rc3ds_memory_range *range = &moment->ranges[each];
        if (address >= range->start && address < range->start + range->size) {
            uint32_t offset = (uint32_t)(address - range->start);
            uint32_t page = (offset_in_page(range->start) + offset) / PAGE_SIZE;
            block_walk walk = {.ranges = moment->ranges, .count = moment->range_count};
            walk.range = each;
            walk.offset = page == 0 ? 0 : page * PAGE_SIZE - offset_in_page(range->start);
            *index = before + page;
            return block_here(&walk, found);
        }
        before += blocks_of(range);
    }
    return false;
}

/* A page of its own for a block of zeros. The oldest moments make room, and the last of
   them is the one that needs it. */
static bool give_page(rc3ds_history *history, const rc3ds_moment *moment, uint16_t *page)
{
    while (!take_page(history, page)) {
        bool own = history->moments[0] == moment;
        forget(history, 0);
        if (own)
            return false;
    }
    memset(page_at(history, *page), 0, PAGE_SIZE);
    return true;
}

static bool rewrite_block(rc3ds_history *history, const rc3ds_moment *moment, uint32_t index,
                          const block *piece, uint32_t offset, const uint8_t *source, uint32_t size)
{
    uint16_t *reference = reference_at(history, moment, index);
    if (*reference == LEFT_OUT || (*reference == ZEROS && source == NULL))
        return true;
    if (*reference == ZEROS) {
        uint16_t page;
        if (!give_page(history, moment, &page))
            return false;
        *reference = page;
    }
    uint8_t *kept = page_at(history, *reference) + offset;
    if (source == NULL)
        memset(kept, 0, size);
    else
        memcpy(kept, source, size);
    if (is_whole(piece))
        history->digests[*reference] = rc3ds_lines_digest(page_at(history, *reference), PAGE_SIZE);
    return true;
}

static void rewrite_moment(rc3ds_history *history, const rc3ds_moment *moment,
                           const uint8_t *target, const uint8_t *source, uint32_t size)
{
    for (uint32_t done = 0; done < size;) {
        block piece;
        uint32_t index;
        uint32_t left = size - done;
        uint32_t step = PAGE_SIZE - offset_in_page(target + done);
        if (find_block(moment, target + done, &piece, &index)) {
            uint32_t offset = (uint32_t)(target + done - piece.start);
            step = piece.size - offset;
            uint32_t length = step < left ? step : left;
            if (!rewrite_block(history, moment, index, &piece, offset,
                               source == NULL ? NULL : source + done, length))
                return;
        }
        done += step < left ? step : left;
    }
}

void rc3ds_history_rewrite(rc3ds_history *history, const uint8_t *target, const uint8_t *source,
                           uint32_t size)
{
    for (uint32_t age = 1; age <= history->count; age++)
        rewrite_moment(history, history->moments[history->count - age], target, source, size);
}

void rc3ds_history_forget_first(rc3ds_history *history)
{
    if (history->count > 0)
        forget(history, 0);
}

void rc3ds_history_forget_after(rc3ds_history *history, uint32_t frame)
{
    while (history->count > 0 && history->moments[history->count - 1]->frame > frame)
        forget(history, history->count - 1);
}

void rc3ds_history_forget_all(rc3ds_history *history)
{
    while (history->count > 0)
        forget(history, history->count - 1);
}

uint32_t rc3ds_history_used(const rc3ds_history *history)
{
    return (history->page_count - history->spare_count) * PAGE_SIZE;
}
