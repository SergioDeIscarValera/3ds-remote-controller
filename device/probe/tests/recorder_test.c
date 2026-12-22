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

static bool go_back(uint32_t frame)
{
    const rc3ds_moment *moment = rc3ds_recorder_find(&recorder, frame);
    if (moment == NULL)
        return false;
    uint32_t machine;
    memcpy(&machine, rc3ds_recorder_machine(moment), sizeof machine);
    CHECK(machine == moment->frame * 3u);
    rc3ds_recorder_go_back(&recorder, moment, NOTHING);
    return true;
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
        CHECK(go_back(recorder.loop_from));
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
    CHECK(go_back(frame));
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
    CHECK(rc3ds_recorder_find(&recorder, 50) == NULL);
}

static void a_loop_runs_its_frames_again_and_again(void)
{
    record();
    run(60);
    rc3ds_recorder_loop(&recorder, 23, 41);
    CHECK(go_back(23));
    run(3);
    CHECK(game.frame == 23);
    game_memory begin = game;
    run(18);
    CHECK(game.frame == 41);
    game_memory end = game;

    for (uint32_t turn = 1; turn <= 5; turn++) {
        run(1);
        CHECK(game.frame == 24);
        CHECK(rc3ds_recorder_find(&recorder, 23)->frame == 23);
        run(17);
        CHECK(memcmp(&game, &end, sizeof game) == 0);
        CHECK(rc3ds_recorder_status_now(&recorder).loops == turn);
    }
    rc3ds_recorder_go_back(&recorder, rc3ds_recorder_find(&recorder, 23), NOTHING);
    CHECK(memcmp(&game, &begin, sizeof game) == 0);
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
    CHECK(rc3ds_recorder_find(&recorder, status.first - 1) == NULL);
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
    CHECK(rc3ds_recorder_find(&recorder, 10) == NULL);
}

int main(void)
{
    RUN(a_replay_repeats_every_frame);
    RUN(the_end_of_a_replay_records_again);
    RUN(the_time_goes_on_from_where_the_replay_ends);
    RUN(taking_over_drops_what_lay_ahead);
    RUN(a_loop_runs_its_frames_again_and_again);
    RUN(tells_where_a_replay_strays);
    RUN(a_wait_that_asks_the_time_does_not_fill_the_journal);
    RUN(a_long_recording_loses_its_oldest_frames);
    RUN(starting_over_forgets_the_recording);
    RUN(a_stopped_recorder_leaves_the_game_alone);
    return check_failures != 0;
}
