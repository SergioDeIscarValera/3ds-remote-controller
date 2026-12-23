#include "rc3ds/recorder.h"

#include "rc3ds/crc32.h"

#include <string.h>

#define JOURNAL_SHARE 32u
#define LONGEST_JOURNAL (1u << 18)
/* A game that waits by asking the time again and again would fill the journal. */
#define TICKS_PER_FRAME 64u

typedef struct {
    rc3ds_journal_place place;
    _Alignas(uint64_t) uint8_t machine[RC3DS_RECORDER_MACHINE_SIZE];
} moment_notes;

_Static_assert(sizeof(moment_notes) <= RC3DS_HISTORY_NOTES_SIZE, "the notes fit in a moment");

static const moment_notes *notes_of(const rc3ds_moment *moment)
{
    return (const moment_notes *)(const void *)moment->notes;
}

static void publish(rc3ds_recorder *recorder)
{
    const rc3ds_history *history = &recorder->history;
    atomic_store(&recorder->first,
                 history->count == 0 ? RC3DS_RECORDER_NOWHERE : history->moments[0]->frame);
    atomic_store(&recorder->moments, history->count);
    atomic_store(&recorder->used, rc3ds_history_used(history));
}

void rc3ds_recorder_start(rc3ds_recorder *recorder, uint8_t *room, uint32_t size, uint32_t interval)
{
    uint32_t to_word = (uint32_t)(-(uintptr_t)room % sizeof(uint32_t));
    uint32_t journal_size = size / JOURNAL_SHARE;
    if (journal_size > LONGEST_JOURNAL)
        journal_size = LONGEST_JOURNAL;
    journal_size -= journal_size % sizeof(uint32_t);
    recorder->interval = interval;
    recorder->words = (uint32_t *)(void *)(room + to_word);
    recorder->word_count = journal_size / sizeof(uint32_t);
    rc3ds_history_init(&recorder->history, room + to_word + journal_size,
                       size - to_word - journal_size);
    rc3ds_recorder_start_again(recorder);
}

void rc3ds_recorder_start_again(rc3ds_recorder *recorder)
{
    rc3ds_history_forget_all(&recorder->history);
    rc3ds_journal_init(&recorder->journal, recorder->words, recorder->word_count);
    recorder->frame = 0;
    recorder->next_moment = 0;
    recorder->loop_from = RC3DS_RECORDER_NOWHERE;
    recorder->loop_until = RC3DS_RECORDER_NOWHERE;
    atomic_store(&recorder->taken_over, false);
    atomic_store(&recorder->last, 0);
    recorder->watched_size = 0;
    atomic_store(&recorder->strayed, RC3DS_RECORDER_NOWHERE);
    atomic_store(&recorder->changed, RC3DS_RECORDER_NOWHERE);
    atomic_store(&recorder->loops, 0);
    publish(recorder);
    atomic_store(&recorder->mode, RC3DS_RECORDER_RECORDS);
}

void rc3ds_recorder_stop(rc3ds_recorder *recorder)
{
    atomic_store(&recorder->mode, RC3DS_RECORDER_OFF);
    rc3ds_history_forget_all(&recorder->history);
    publish(recorder);
}

static void stray(rc3ds_recorder *recorder)
{
    if (atomic_load(&recorder->strayed) == RC3DS_RECORDER_NOWHERE)
        atomic_store(&recorder->strayed, recorder->frame);
}

/* Where a moment is due: right away when the one before is far, as going back to what comes
   now would replay all there is in between. */
static uint32_t due(const rc3ds_recorder *recorder)
{
    const rc3ds_moment *before = rc3ds_history_find(&recorder->history, recorder->frame);
    return before == NULL ? recorder->frame : before->frame + recorder->interval;
}

/* Records again from where the replay is. */
static void record_from_here(rc3ds_recorder *recorder)
{
    rc3ds_journal_cut(&recorder->journal);
    rc3ds_history_forget_after(&recorder->history, recorder->frame);
    recorder->loop_until = RC3DS_RECORDER_NOWHERE;
    recorder->next_moment = due(recorder);
    atomic_store(&recorder->last, recorder->frame);
    publish(recorder);
    atomic_store(&recorder->mode, RC3DS_RECORDER_RECORDS);
}

static bool replays(rc3ds_recorder *recorder)
{
    if (atomic_load(&recorder->mode) != RC3DS_RECORDER_REPLAYS)
        return false;
    if (!atomic_load(&recorder->taken_over) && recorder->journal.read != recorder->journal.written)
        return true;
    record_from_here(recorder);
    return false;
}

static void forget_the_unreachable(rc3ds_recorder *recorder)
{
    rc3ds_history *history = &recorder->history;
    uint32_t count = history->count;
    while (history->count > 0 &&
           !rc3ds_journal_reaches(&recorder->journal, &notes_of(history->moments[0])->place))
        rc3ds_history_forget_first(history);
    if (history->count != count)
        publish(recorder);
}

static rc3ds_recorder_order record_frame(rc3ds_recorder *recorder, uint32_t frame)
{
    forget_the_unreachable(recorder);
    recorder->frame_place = rc3ds_journal_end(&recorder->journal);
    rc3ds_journal_write_frame(&recorder->journal, frame);
    atomic_store(&recorder->last, frame);
    return frame >= recorder->next_moment ? RC3DS_RECORDER_KEEP : RC3DS_RECORDER_GO_ON;
}

static bool is_kept(const rc3ds_recorder *recorder, uint32_t frame)
{
    const rc3ds_moment *moment = rc3ds_history_find(&recorder->history, frame);
    return moment != NULL && moment->frame == frame;
}

/* As frame starts, sees whether the one before changed what is watched. */
static void watch(rc3ds_recorder *recorder, uint32_t frame)
{
    if (recorder->watched_size == 0)
        return;
    uint32_t crc = rc3ds_crc32(recorder->watched, recorder->watched_size);
    if (crc != recorder->watched_crc)
        atomic_store(&recorder->changed, frame - 1);
    recorder->watched_crc = crc;
}

static rc3ds_recorder_order replay_frame(rc3ds_recorder *recorder, uint32_t frame)
{
    uint32_t replayed;
    recorder->frame_place = rc3ds_journal_here(&recorder->journal);
    watch(recorder, frame);
    if (!rc3ds_journal_read_frame(&recorder->journal, &replayed)) {
        record_from_here(recorder);
        return record_frame(recorder, frame);
    }
    if (recorder->loop_until == RC3DS_RECORDER_NOWHERE)
        return RC3DS_RECORDER_GO_ON;
    if (frame >= recorder->loop_until) {
        atomic_fetch_add(&recorder->loops, 1);
        return RC3DS_RECORDER_GO_BACK;
    }
    return frame == recorder->loop_from && !is_kept(recorder, frame) ? RC3DS_RECORDER_KEEP
                                                                     : RC3DS_RECORDER_GO_ON;
}

rc3ds_recorder_order rc3ds_recorder_frame(rc3ds_recorder *recorder, uint32_t frame)
{
    if (atomic_load(&recorder->mode) == RC3DS_RECORDER_OFF)
        return RC3DS_RECORDER_GO_ON;
    bool replaying = replays(recorder);
    recorder->frame = frame;
    recorder->ticks = 0;
    return replaying ? replay_frame(recorder, frame) : record_frame(recorder, frame);
}

bool rc3ds_recorder_keep(rc3ds_recorder *recorder, rc3ds_memory_map memory, rc3ds_memory_map except,
                         const void *machine, uint32_t machine_size)
{
    rc3ds_moment *moment = rc3ds_history_keep(&recorder->history, recorder->frame, memory, except);
    recorder->next_moment = recorder->frame + recorder->interval;
    if (moment != NULL) {
        moment_notes *notes = (moment_notes *)(void *)moment->notes;
        notes->place = recorder->frame_place;
        memcpy(notes->machine, machine, machine_size);
    }
    publish(recorder);
    return moment != NULL;
}

void rc3ds_recorder_rest(rc3ds_recorder *recorder, uint32_t frames)
{
    if (frames > recorder->interval)
        recorder->next_moment = recorder->frame + frames;
}

static const rc3ds_moment *find(const rc3ds_recorder *recorder, uint32_t frame)
{
    const rc3ds_moment *moment = rc3ds_history_find(&recorder->history, frame);
    bool reached =
        moment != NULL && rc3ds_journal_reaches(&recorder->journal, &notes_of(moment)->place);
    return reached ? moment : NULL;
}

static bool is_recorded(rc3ds_recorder *recorder, const rc3ds_replay *wanted)
{
    uint32_t last = atomic_load(&recorder->last);
    return wanted->frame <= last &&
           (wanted->until == RC3DS_RECORDER_NOWHERE || wanted->until <= last) &&
           (wanted->watched_size == 0 || wanted->frame > 0);
}

const rc3ds_moment *rc3ds_recorder_aim(rc3ds_recorder *recorder, const rc3ds_replay *wanted)
{
    if (!is_recorded(recorder, wanted))
        return NULL;
    const rc3ds_moment *moment =
        find(recorder, wanted->watched_size == 0 ? wanted->frame : wanted->frame - 1);
    if (moment == NULL)
        return NULL;
    recorder->loop_from = wanted->frame;
    recorder->loop_until = wanted->until;
    recorder->watched = wanted->watched;
    recorder->watched_size = wanted->watched_size;
    atomic_store(&recorder->loops, 0);
    atomic_store(&recorder->strayed, RC3DS_RECORDER_NOWHERE);
    atomic_store(&recorder->changed, RC3DS_RECORDER_NOWHERE);
    return moment;
}

const rc3ds_moment *rc3ds_recorder_loop_start(const rc3ds_recorder *recorder)
{
    return find(recorder, recorder->loop_from);
}

const void *rc3ds_recorder_machine(const rc3ds_moment *moment)
{
    return notes_of(moment)->machine;
}

void rc3ds_recorder_go_back(rc3ds_recorder *recorder, const rc3ds_moment *moment,
                            rc3ds_memory_map except)
{
    rc3ds_history_restore(&recorder->history, moment, except);
    rc3ds_journal_go_to(&recorder->journal, &notes_of(moment)->place);
    recorder->frame = moment->frame;
    recorder->watched_crc = rc3ds_crc32(recorder->watched, recorder->watched_size);
    atomic_store(&recorder->taken_over, false);
    atomic_store(&recorder->mode, RC3DS_RECORDER_REPLAYS);
}

uint64_t rc3ds_recorder_tick(rc3ds_recorder *recorder, uint64_t now)
{
    uint64_t tick;
    if (atomic_load(&recorder->mode) == RC3DS_RECORDER_OFF)
        return now;
    bool replaying = replays(recorder);
    if (recorder->ticks == TICKS_PER_FRAME)
        return now;
    recorder->ticks++;
    if (!replaying) {
        rc3ds_journal_write_tick(&recorder->journal, now);
        return now;
    }
    if (rc3ds_journal_read_tick(&recorder->journal, &tick))
        return tick;
    stray(recorder);
    return now;
}

bool rc3ds_recorder_replays_pad(rc3ds_recorder *recorder, rc3ds_pad *pad)
{
    if (!replays(recorder))
        return false;
    if (rc3ds_journal_read_pad(&recorder->journal, pad))
        return true;
    stray(recorder);
    return false;
}

void rc3ds_recorder_pad(rc3ds_recorder *recorder, const rc3ds_pad *pad)
{
    if (atomic_load(&recorder->mode) == RC3DS_RECORDER_RECORDS)
        rc3ds_journal_write_pad(&recorder->journal, pad);
}

uint32_t rc3ds_recorder_records(rc3ds_recorder *recorder)
{
    return atomic_load(&recorder->mode) == RC3DS_RECORDER_RECORDS ? recorder->frame
                                                                  : RC3DS_RECORDER_NOWHERE;
}

void rc3ds_recorder_take_over(rc3ds_recorder *recorder)
{
    atomic_store(&recorder->taken_over, true);
}

rc3ds_recorder_status rc3ds_recorder_status_now(rc3ds_recorder *recorder)
{
    return (rc3ds_recorder_status){
        .mode = (rc3ds_recorder_mode)atomic_load(&recorder->mode),
        .first = atomic_load(&recorder->first),
        .last = atomic_load(&recorder->last),
        .strayed = atomic_load(&recorder->strayed),
        .changed = atomic_load(&recorder->changed),
        .loops = atomic_load(&recorder->loops),
        .moments = atomic_load(&recorder->moments),
        .used = atomic_load(&recorder->used),
    };
}
