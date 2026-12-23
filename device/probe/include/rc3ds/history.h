#ifndef RC3DS_HISTORY_H
#define RC3DS_HISTORY_H

#include "rc3ds/pages.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_HISTORY_PAGE_SIZE RC3DS_PAGE_SIZE
/* What a page takes of the room, with what is noted about it. */
#define RC3DS_HISTORY_PAGE_ROOM (RC3DS_HISTORY_PAGE_SIZE + 12u)
#define RC3DS_HISTORY_MOMENTS 64u
#define RC3DS_HISTORY_RANGES 16u
#define RC3DS_HISTORY_TABLES 16u
#define RC3DS_HISTORY_NOTES_SIZE 256u

typedef struct {
    uint8_t *start;
    uint32_t size;
} rc3ds_memory_range;

/* Ranges in the order of their addresses, none empty nor over another. */
typedef struct {
    const rc3ds_memory_range *ranges;
    uint32_t count;
} rc3ds_memory_map;

/* What the memory held at the start of a frame. notes is whatever else belongs to that
   moment and does not lie in the memory. A pinned moment is only forgotten when asked. */
typedef struct {
    uint32_t frame;
    bool pinned;
    uint32_t range_count;
    rc3ds_memory_range ranges[RC3DS_HISTORY_RANGES];
    uint32_t page_count;
    uint16_t tables[RC3DS_HISTORY_TABLES];
    _Alignas(uint64_t) uint8_t notes[RC3DS_HISTORY_NOTES_SIZE];
} rc3ds_moment;

/* Moments of a game's memory. Each keeps only the pages that differ from those of the
   moment before, so many fit where one whole copy would. The digest of a page tells whether
   the memory still holds the same, so what is kept is not read again. When the room runs out, old
   moments go first, one in between others before the first of them all. */
typedef struct {
    uint8_t *pages;
    uint64_t *digests;
    uint64_t digest_of_zeros;
    uint16_t *uses;
    uint16_t *spare;
    uint32_t page_count;
    uint32_t spare_count;
    rc3ds_moment *moments[RC3DS_HISTORY_MOMENTS];
    uint32_t count;
    rc3ds_moment pool[RC3DS_HISTORY_MOMENTS];
} rc3ds_history;

/* Keeps the pages in room, which needs no alignment. */
void rc3ds_history_init(rc3ds_history *history, uint8_t *room, uint32_t size);

/* Copies what memory holds now. What lies in except is neither read, where it covers a
   whole page, nor put back. It takes the place of a moment of the same frame. NULL when it
   does not fit even without the moments that may go. */
rc3ds_moment *rc3ds_history_keep(rc3ds_history *history, uint32_t frame, rc3ds_memory_map memory,
                                 rc3ds_memory_map except);

/* The latest moment at or before a frame, or NULL. */
rc3ds_moment *rc3ds_history_find(const rc3ds_history *history, uint32_t frame);

/* Puts the memory back as it was. */
void rc3ds_history_restore(const rc3ds_history *history, const rc3ds_moment *moment,
                           rc3ds_memory_map except);

/* Changes size bytes at target in every moment, to those at source or to zeros when it
   is NULL, as if they had always been so. Moments go if the change does not fit. */
void rc3ds_history_rewrite(rc3ds_history *history, const uint8_t *target, const uint8_t *source,
                           uint32_t size);

void rc3ds_history_forget_first(rc3ds_history *history);
void rc3ds_history_forget_after(rc3ds_history *history, uint32_t frame);
void rc3ds_history_forget_all(rc3ds_history *history);

/* The bytes that the moments take. */
uint32_t rc3ds_history_used(const rc3ds_history *history);

#endif
