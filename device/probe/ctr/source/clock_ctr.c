/* The clock of the game's main thread. It stands still while the game is held, and tells a
   game that went back in time what it told it then. Every way to read the time comes down
   to svcGetSystemTick, which this wraps. Other threads see the system's own. */
#include "clock_ctr.h"

#include "recording_ctr.h"
#include "threads_ctr.h"

#include <3ds.h>

u64 __real_svcGetSystemTick(void);

static struct {
    u64 behind;
    bool playing;
} game_clock;

u64 ctr_clock_now(void)
{
    return __real_svcGetSystemTick();
}

void ctr_clock_enter_probe(void)
{
    game_clock.playing = false;
}

void ctr_clock_leave_probe(void)
{
    game_clock.playing = true;
}

bool ctr_clock_in_the_game(void)
{
    return game_clock.playing;
}

void ctr_clock_skip(u64 ticks)
{
    game_clock.behind += ticks;
}

u64 __wrap_svcGetSystemTick(void)
{
    u64 now = __real_svcGetSystemTick();
    if ((!game_clock.playing && game_clock.behind == 0) || !ctr_on_the_main_thread())
        return now;
    u64 told = now - game_clock.behind;
    if (game_clock.playing) {
        told = ctr_recording_tick(told);
        game_clock.behind = now - told;
    }
    return told;
}
