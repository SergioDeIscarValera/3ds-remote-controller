#include "check.h"
#include "rc3ds/recorder.h"

#include <string.h>

#define ROOM_SIZE (1u << 20)
#define INTERVAL 10u

/* A small game whose every frame depends on the one before, the time and the input. */
typedef struct {
    uint32_t frame;
    uint32_t sum;
    uint64_t started_at;
    int32_t position;
    uint8_t trail[6000];
} game_memory;

static game_memory game;
static uint8_t room[ROOM_SIZE];
static rc3ds_recorder recorder;

/* The world outside the game, which never repeats itself. */
static uint64_t now;
static uint64_t behind;
static uint32_t pressed;
static uint32_t extra_questions;

static const rc3ds_memory_map NOTHING = {NULL, 0};

static rc3ds_memory_map memory(void)
{
    static const rc3ds_memory_range all = {(uint8_t *)&game, sizeof game};
    return (rc3ds_memory_map){&all, 1};
}

static uint64_t ask_time(void)
{
    now += 4481;
    uint64_t tick = rc3ds_recorder_tick(&recorder, now - behind);
    behind = now - tick;
    return tick;
}

static uint32_t scan(void)
{
    rc3ds_pad pad = {.held = pressed};
    pressed = pressed * 1103515245u + 12345u;
    if (!rc3ds_recorder_replays_pad(&recorder, &pad))
        rc3ds_recorder_pad(&recorder, &pad);
    return pad.held;
}

static void play_frame(void)
{
    uint64_t tick = ask_time();
    uint32_t held = scan();
    for (uint32_t question = 0; question < extra_questions; question++)
        ask_time();
    if (game.frame == 0)
        game.started_at = tick;
    game.sum = game.sum * 31u + (uint32_t)(tick - game.started_at) + held;
    game.position += (int32_t)(held & 7u) - 3;
    game.trail[(game.sum >> 3) % sizeof game.trail] ^= (uint8_t)held;
    game.frame++;
}

static bool go_to(const rc3ds_moment *moment)
{
    if (moment == NULL)
        return false;
    uint32_t machine;
    memcpy(&machine, rc3ds_recorder_machine(moment), sizeof machine);
    CHECK(machine == moment->frame * 3u);
    rc3ds_recorder_go_back(&recorder, moment, NOTHING);
    return true;
}

static const rc3ds_moment *aim(uint32_t frame, uint32_t until)
{
    return rc3ds_recorder_aim(&recorder, &(rc3ds_replay){.frame = frame, .until = until});
}

static const rc3ds_moment *aim_and_watch(uint32_t frame, const uint8_t *watched)
{
    return rc3ds_recorder_aim(&recorder, &(rc3ds_replay){.frame = frame,
                                                         .until = RC3DS_RECORDER_NOWHERE,
                                                         .watched = watched,
                                                         .watched_size = 1});
}

static bool is_recorded(uint32_t frame)
{
    return aim(frame, RC3DS_RECORDER_NOWHERE) != NULL;
}

/* Starts a frame, wherever that leads. */
static void start_frame(void)
{
    uint32_t machine = game.frame * 3u;
    switch (rc3ds_recorder_frame(&recorder, game.frame)) {
    case RC3DS_RECORDER_GO_ON:
        return;
    case RC3DS_RECORDER_KEEP:
        CHECK(rc3ds_recorder_keep(&recorder, memory(), NOTHING, &machine, sizeof machine));
        return;
    case RC3DS_RECORDER_GO_BACK:
        CHECK(go_to(rc3ds_recorder_loop_start(&recorder)));
        start_frame();
        return;
    }
}

static void run(uint32_t frames)
{
    for (uint32_t each = 0; each < frames; each++) {
        start_frame();
        play_frame();
    }
}

/* Goes to where a frame starts. */
static void rewind_to(uint32_t frame)
{
    CHECK(go_to(aim(frame, RC3DS_RECORDER_NOWHERE)));
    run(frame - game.frame);
    start_frame();
}

static void record(void)
{
    memset(&game, 0, sizeof game);
    now = 1u << 20;
    behind = 0;
    pressed = 77;
    extra_questions = 0;
    rc3ds_recorder_start(&recorder, room, sizeof room, INTERVAL);
}

static void a_replay_repeats_every_frame(void)
{
    static game_memory seen[100];
    record();
    for (uint32_t frame = 0; frame < 100; frame++) {
        run(1);
        seen[frame] = game;
    }

    rewind_to(37);

    CHECK(memcmp(&game, &seen[36], sizeof game) == 0);
    play_frame();
    CHECK(memcmp(&game, &seen[37], sizeof game) == 0);
    run(62);
    CHECK(memcmp(&game, &seen[99], sizeof game) == 0);
    rc3ds_recorder_status status = rc3ds_recorder_status_now(&recorder);
    CHECK(status.mode == RC3DS_RECORDER_REPLAYS && status.strayed == RC3DS_RECORDER_NOWHERE);
    CHECK(status.first == 0 && status.last == 99);
}

static void the_end_of_a_replay_records_again(void)
{
    record();
    run(25);
    rewind_to(20);
    play_frame();

    run(20);

    rc3ds_recorder_status status = rc3ds_recorder_status_now(&recorder);
    CHECK(status.mode == RC3DS_RECORDER_RECORDS && status.last == 40);
    game_memory end = game;
    rewind_to(22);
    play_frame();
    run(18);
    CHECK(memcmp(&game, &end, sizeof game) == 0);
}

static void a_frame_kept_is_there_whatever_the_code_before_it_does_now(void)
{
    record();
    run(24);
    start_frame();
    uint32_t machine = game.frame * 3u;
    CHECK(rc3ds_recorder_keep(&recorder, memory(), NOTHING, &machine, sizeof machine));
    game_memory kept = game;
    rewind_to(21);
    game.sum++;
    play_frame();

    rewind_to(24);

    CHECK(memcmp(&game, &kept, sizeof game) == 0);
    play_frame();
    run(10);
    CHECK(rc3ds_recorder_status_now(&recorder).mode == RC3DS_RECORDER_RECORDS);
    CHECK(rc3ds_recorder_status_now(&recorder).last == 34);
}

static void the_time_goes_on_from_where_the_replay_ends(void)
{
    record();
    run(30);
    uint64_t last = now - behind;
    now += 1u << 30;
    rewind_to(12);
    play_frame();
    run(17);

    start_frame();
    uint64_t tick = ask_time();

    CHECK(tick > last && tick - last < 10000);
}

static void tells_which_frame_is_being_recorded(void)
{
    record();
    run(30);
    CHECK(rc3ds_recorder_records(&recorder) == 29);
    rewind_to(20);
    run(1);
    CHECK(rc3ds_recorder_records(&recorder) == RC3DS_RECORDER_NOWHERE);
    rc3ds_recorder_take_over(&recorder);
    run(1);
    CHECK(rc3ds_recorder_records(&recorder) == game.frame - 1);
}

static void taking_over_drops_what_lay_ahead(void)
{
    record();
    run(50);
    game_memory end = game;
    rewind_to(15);

    rc3ds_recorder_take_over(&recorder);
    play_frame();
    run(34);

    rc3ds_recorder_status status = rc3ds_recorder_status_now(&recorder);
    CHECK(status.mode == RC3DS_RECORDER_RECORDS && status.last == 49);
    CHECK(game.frame == 50 && memcmp(&game, &end, sizeof game) != 0);
    CHECK(!is_recorded(50));
}

static void a_loop_runs_its_frames_again_and_again(void)
{
    record();
    run(60);
    CHECK(aim(23, 60) == NULL);
    CHECK(go_to(aim(23, 41)));
    run(3);
    CHECK(game.frame == 23);
    game_memory begin = game;
    run(18);
    CHECK(game.frame == 41);
    game_memory end = game;

    for (uint32_t turn = 1; turn <= 5; turn++) {
        run(1);
        CHECK(game.frame == 24);
        CHECK(rc3ds_recorder_loop_start(&recorder)->frame == 23);
        run(17);
        CHECK(memcmp(&game, &end, sizeof game) == 0);
        CHECK(rc3ds_recorder_status_now(&recorder).loops == turn);
    }
    CHECK(go_to(rc3ds_recorder_loop_start(&recorder)));
    CHECK(memcmp(&game, &begin, sizeof game) == 0);
}

static void tells_the_last_frame_that_changed_what_is_watched(void)
{
    static uint8_t seen[60];
    const uint8_t *watched = (const uint8_t *)&game.position + 1;
    record();
    for (uint32_t frame = 0; frame < 60; frame++) {
        run(1);
        seen[frame] = *watched;
    }
    uint32_t found = 0;

    for (uint32_t frame = 1; frame < 60; frame++) {
        const rc3ds_moment *moment = aim_and_watch(frame, watched);
        CHECK(moment->frame < frame);
        go_to(moment);
        run(frame - game.frame);
        start_frame();
        uint32_t expected = RC3DS_RECORDER_NOWHERE;
        for (uint32_t before = moment->frame; before < frame; before++)
            if (seen[before] != (before == 0 ? 0 : seen[before - 1]))
                expected = before;
        CHECK(rc3ds_recorder_status_now(&recorder).changed == expected);
        found += expected == RC3DS_RECORDER_NOWHERE ? 0 : 1;
    }
    CHECK(found > 0);
    CHECK(aim_and_watch(0, watched) == NULL);
}

static void moments_come_later_when_they_cost_the_game_too_much(void)
{
    record();
    run(1);
    rc3ds_recorder_rest(&recorder, 1);
    run(INTERVAL);
    CHECK(rc3ds_recorder_status_now(&recorder).moments == 2);

    rc3ds_recorder_rest(&recorder, INTERVAL * 3);
    run(INTERVAL * 3 - 1);
    CHECK(rc3ds_recorder_status_now(&recorder).moments == 2);
    run(1);
    CHECK(rc3ds_recorder_status_now(&recorder).moments == 3);
}

static void a_moment_is_kept_as_soon_as_a_long_replay_is_over(void)
{
    record();
    run(1);
    rc3ds_recorder_rest(&recorder, INTERVAL * 3);
    run(INTERVAL * 3 - 1);
    rewind_to(INTERVAL * 2);
    CHECK(rc3ds_recorder_status_now(&recorder).moments == 1);

    rc3ds_recorder_take_over(&recorder);
    play_frame();
    run(1);

    CHECK(rc3ds_recorder_status_now(&recorder).moments == 2);
    CHECK(aim(INTERVAL * 2 + 1, RC3DS_RECORDER_NOWHERE)->frame == INTERVAL * 2 + 1);
}

static void tells_where_a_replay_strays(void)
{
    record();
    run(40);
    rewind_to(30);
    play_frame();
    extra_questions = 1;

    run(2);

    CHECK(rc3ds_recorder_status_now(&recorder).strayed == 31);
}

static void a_wait_that_asks_the_time_does_not_fill_the_journal(void)
{
    record();
    extra_questions = 5000;
    run(100);
    game_memory end = game;
    CHECK(rc3ds_recorder_status_now(&recorder).first == 0);

    rewind_to(98);
    play_frame();
    run(1);

    CHECK(memcmp(&game, &end, sizeof game) == 0);
    CHECK(rc3ds_recorder_status_now(&recorder).strayed == RC3DS_RECORDER_NOWHERE);
}

static void a_long_recording_loses_its_oldest_frames(void)
{
    record();
    run(20000);

    rc3ds_recorder_status status = rc3ds_recorder_status_now(&recorder);
    CHECK(status.first > 0 && status.first < 19000 && status.last == 19999);
    CHECK(!is_recorded(status.first - 1));
    game_memory end = game;
    rewind_to(status.first);
    play_frame();
    run(19999 - status.first);
    CHECK(memcmp(&game, &end, sizeof game) == 0);
}

static void starting_over_forgets_the_recording(void)
{
    record();
    run(30);

    memset(&game, 0, sizeof game);
    rc3ds_recorder_start_again(&recorder);
    run(5);

    rc3ds_recorder_status status = rc3ds_recorder_status_now(&recorder);
    CHECK(status.first == 0 && status.last == 4 && status.moments == 1);
}

static void a_stopped_recorder_leaves_the_game_alone(void)
{
    record();
    run(30);

    rc3ds_recorder_stop(&recorder);
    run(5);

    CHECK(rc3ds_recorder_status_now(&recorder).mode == RC3DS_RECORDER_OFF);
    CHECK(!is_recorded(10));
}

int main(void)
{
    RUN(a_replay_repeats_every_frame);
    RUN(the_end_of_a_replay_records_again);
    RUN(a_frame_kept_is_there_whatever_the_code_before_it_does_now);
    RUN(the_time_goes_on_from_where_the_replay_ends);
    RUN(tells_which_frame_is_being_recorded);
    RUN(taking_over_drops_what_lay_ahead);
    RUN(a_loop_runs_its_frames_again_and_again);
    RUN(tells_the_last_frame_that_changed_what_is_watched);
    RUN(moments_come_later_when_they_cost_the_game_too_much);
    RUN(a_moment_is_kept_as_soon_as_a_long_replay_is_over);
    RUN(tells_where_a_replay_strays);
    RUN(a_wait_that_asks_the_time_does_not_fill_the_journal);
    RUN(a_long_recording_loses_its_oldest_frames);
    RUN(starting_over_forgets_the_recording);
    RUN(a_stopped_recorder_leaves_the_game_alone);
    return check_failures != 0;
}
