#include "game_recording.h"

#include "rc3ds/recorder.h"

#include <stdlib.h>
#include <string.h>

enum {
    ROOM_CAPACITY = 4 << 20,
    SMALLEST_ROOM = 1 << 18,
    EXCEPTIONS_CAPACITY = 1024,
};

static struct {
    recorded_game game;
    rc3ds_memory_range memory[RC3DS_HISTORY_RANGES];
    rc3ds_memory_range except[EXCEPTIONS_CAPACITY];
    uint32_t except_count;
    rc3ds_recorder recorder;
    uint8_t room[ROOM_CAPACITY];
    uint32_t room_size;
    bool started;
    bool went;
} recording;

static int by_address(const void *left, const void *right)
{
    const rc3ds_memory_range *one = left;
    const rc3ds_memory_range *other = right;
    return (one->start > other->start) - (one->start < other->start);
}

static rc3ds_memory_map memory(void)
{
    return (rc3ds_memory_map){recording.memory, recording.game.memory.count};
}

static rc3ds_memory_map exceptions(void)
{
    return (rc3ds_memory_map){recording.except, recording.except_count};
}

static bool keep(void)
{
    const rc3ds_input_keys *keys = &recording.game.input->keys;
    return rc3ds_recorder_keep(&recording.recorder, memory(), exceptions(), keys, sizeof *keys);
}

static void go(const rc3ds_moment *moment, uint32_t to_run)
{
    rc3ds_recorder_go_back(&recording.recorder, moment, exceptions());
    memcpy(&recording.game.input->keys, rc3ds_recorder_machine(moment),
           sizeof recording.game.input->keys);
    rc3ds_pacer_place(recording.game.pacer, moment->frame, to_run);
    rc3ds_crash_forget(recording.game.crash);
    recording.went = true;
}

static rc3ds_recorder_order start_frame(void)
{
    return rc3ds_recorder_frame(&recording.recorder, rc3ds_pacer_started(recording.game.pacer));
}

bool game_recording_started(void)
{
    return recording.started;
}

uint32_t game_recording_records(void)
{
    return recording.started ? rc3ds_recorder_records(&recording.recorder) : RC3DS_RECORDER_NOWHERE;
}

void game_recording_frame(void)
{
    if (!recording.started)
        return;
    rc3ds_recorder_order order = start_frame();
    if (order == RC3DS_RECORDER_GO_BACK) {
        go(rc3ds_recorder_loop_start(&recording.recorder), RC3DS_PACER_AS_TOLD);
        order = start_frame();
    }
    if (order == RC3DS_RECORDER_KEEP)
        keep();
}

bool game_recording_went(void)
{
    bool went = recording.went;
    recording.went = false;
    return went;
}

void game_recording_scan(const rc3ds_pad *real)
{
    rc3ds_pad pad;
    if (recording.started && rc3ds_recorder_replays_pad(&recording.recorder, &pad)) {
        rc3ds_input_scan_again(recording.game.input, &pad);
        return;
    }
    rc3ds_input_scan(recording.game.input, real);
    if (recording.started)
        rc3ds_recorder_pad(&recording.recorder, rc3ds_input_pad(recording.game.input));
}

void game_recording_write(uint8_t *target, const uint8_t *source, uint32_t size)
{
    if (source == NULL)
        memset(target, 0, size);
    else
        memmove(target, source, size);
    if (recording.started)
        rc3ds_history_rewrite(&recording.recorder.history, target, source, size);
}

void game_recording_start_again(void)
{
    if (recording.started)
        rc3ds_recorder_start_again(&recording.recorder);
}

/* The host names more than this game's memory: what does not lie in it is no exception. */
static bool take_exceptions(const rc3ds_recording_order *order)
{
    recording.except_count = 0;
    for (uint32_t index = 0; index < order->except_count; index++) {
        rc3ds_address_range range = rc3ds_live_range_at(order->except, index);
        const rc3ds_live_port *live = recording.game.live;
        const uint8_t *reached = live->reach(live->context, range.address, range.size);
        if (reached == NULL || range.size == 0)
            continue;
        if (recording.except_count == EXCEPTIONS_CAPACITY)
            return false;
        recording.except[recording.except_count++] =
            (rc3ds_memory_range){(uint8_t *)(uintptr_t)reached, range.size};
    }
    qsort(recording.except, recording.except_count, sizeof recording.except[0], by_address);
    return true;
}

static rc3ds_recording_result start(void *context, const rc3ds_recording_order *order,
                                    uint32_t *room)
{
    (void)context;
    if (rc3ds_crash_happened(recording.game.crash))
        return RC3DS_RECORDING_NO_FRAME;
    recording.room_size = order->room < ROOM_CAPACITY ? order->room : ROOM_CAPACITY;
    *room = recording.room_size;
    if (*room < SMALLEST_ROOM || !take_exceptions(order))
        return RC3DS_RECORDING_NO_ROOM;
    rc3ds_recorder_start(&recording.recorder, recording.room, *room, order->interval);
    recording.started = true;
    uint32_t next = rc3ds_pacer_started(recording.game.pacer);
    rc3ds_recorder_frame(&recording.recorder, next == 0 ? 0 : next - 1);
    return keep() ? RC3DS_RECORDING_DONE : RC3DS_RECORDING_NO_ROOM;
}

static rc3ds_recording_result stop(void *context)
{
    (void)context;
    if (recording.started)
        rc3ds_recorder_stop(&recording.recorder);
    recording.started = false;
    return RC3DS_RECORDING_DONE;
}

static rc3ds_recording_result keep_this(void *context)
{
    (void)context;
    if (!recording.started)
        return RC3DS_RECORDING_NOT_THERE;
    if (rc3ds_crash_happened(recording.game.crash))
        return RC3DS_RECORDING_NO_FRAME;
    return keep() ? RC3DS_RECORDING_DONE : RC3DS_RECORDING_NO_ROOM;
}

static rc3ds_recording_result go_to(void *context, const rc3ds_replay *wanted, uint32_t *moment)
{
    (void)context;
    const rc3ds_moment *aimed =
        recording.started ? rc3ds_recorder_aim(&recording.recorder, wanted) : NULL;
    if (aimed == NULL)
        return RC3DS_RECORDING_NOT_THERE;
    *moment = aimed->frame;
    go(aimed,
       wanted->until == RC3DS_RECORDER_NOWHERE ? wanted->frame - aimed->frame : RC3DS_PACER_FREE);
    return RC3DS_RECORDING_DONE;
}

static rc3ds_recording_status_response status(void *context)
{
    (void)context;
    if (!recording.started)
        return (rc3ds_recording_status_response){.first = RC3DS_RECORDER_NOWHERE,
                                                 .strayed = RC3DS_RECORDER_NOWHERE,
                                                 .changed = RC3DS_RECORDER_NOWHERE};
    rc3ds_recorder_status now = rc3ds_recorder_status_now(&recording.recorder);
    return (rc3ds_recording_status_response){
        .mode = (uint8_t)now.mode,
        .first = now.first,
        .last = now.last,
        .strayed = now.strayed,
        .changed = now.changed,
        .loops = now.loops,
        .moments = now.moments,
        .used = now.used,
        .room = recording.room_size,
    };
}

static void take_over(void *context)
{
    (void)context;
    if (recording.started)
        rc3ds_recorder_take_over(&recording.recorder);
}

rc3ds_recording_port game_recording_open(const recorded_game *game)
{
    recording.game = *game;
    memcpy(recording.memory, game->memory.ranges,
           game->memory.count * sizeof game->memory.ranges[0]);
    qsort(recording.memory, game->memory.count, sizeof recording.memory[0], by_address);
    return (rc3ds_recording_port){
        .start = start,
        .stop = stop,
        .keep = keep_this,
        .go = go_to,
        .status = status,
        .take_over = take_over,
    };
}
