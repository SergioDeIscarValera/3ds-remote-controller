#ifndef RC3DS_JOURNAL_H
#define RC3DS_JOURNAL_H

#include "rc3ds/input.h"

#include <stdbool.h>
#include <stdint.h>

/* What a game learned from outside its memory, in the order it asked: the time and the
   input of each frame. It holds the latest capacity words, a few for each frame. */
typedef struct {
    uint32_t *words;
    uint32_t capacity;
    uint32_t written;
    uint32_t read;
    uint64_t tick;
    rc3ds_pad pad;
} rc3ds_journal;

/* A point to read from. Positions only grow. */
typedef struct {
    uint32_t position;
    uint64_t tick;
    rc3ds_pad pad;
} rc3ds_journal_place;

void rc3ds_journal_init(rc3ds_journal *journal, uint32_t *words, uint32_t capacity);

void rc3ds_journal_write_frame(rc3ds_journal *journal, uint32_t frame);
void rc3ds_journal_write_tick(rc3ds_journal *journal, uint64_t tick);
void rc3ds_journal_write_pad(rc3ds_journal *journal, const rc3ds_pad *pad);

/* Where the next word will be written. */
rc3ds_journal_place rc3ds_journal_end(const rc3ds_journal *journal);

/* Whether the words from there on are still kept. */
bool rc3ds_journal_reaches(const rc3ds_journal *journal, const rc3ds_journal_place *place);

/* Reads from a place on. Until then nothing may be written. */
void rc3ds_journal_go_to(rc3ds_journal *journal, const rc3ds_journal_place *place);

/* Where the next word will be read. */
rc3ds_journal_place rc3ds_journal_here(const rc3ds_journal *journal);

/* Each returns false, and stays where it is, when something else comes next. */
bool rc3ds_journal_read_tick(rc3ds_journal *journal, uint64_t *tick);
bool rc3ds_journal_read_pad(rc3ds_journal *journal, rc3ds_pad *pad);

/* Goes to the start of the next frame, past what is left of this one. False at the end. */
bool rc3ds_journal_read_frame(rc3ds_journal *journal, uint32_t *frame);

/* Forgets what lies ahead, so that writing goes on from here. */
void rc3ds_journal_cut(rc3ds_journal *journal);

#endif
