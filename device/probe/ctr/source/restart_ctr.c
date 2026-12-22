/* Runs the game's main again in the same process, which takes a frame where a new
   process takes seconds.

   A main that returns has closed what it opened. One left in the middle, by a crash,
   has not: what holds the screens is closed here, and the memory it took is lost until
   the game ends. C++ objects with static storage are destroyed first, as on exit, and
   constructed again, unless main was left in the middle. Then they were not destroyed,
   and the program ends without the destructors, which would find each object twice. */
#include "restart_ctr.h"

#include "clock_ctr.h"
#include "frame_start_ctr.h"
#include "threads_ctr.h"

#include <3ds.h>

#include <setjmp.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <unistd.h>

#define FIRST_RANDOM_SEED 1u

extern void *__dso_handle;
void __cxa_finalize(void *object);

int __real_main(int argc, char **argv);
Result __real_gspInit(void);
Result __real_svcCreateEvent(Handle *event, ResetType reset);
void __real_exit(int status) __attribute__((noreturn));

/* Only there in games that use them. */
void C2D_Fini(void) __attribute__((weak));
void C3D_Fini(void) __attribute__((weak));

static struct {
    ctr_restart_hooks hooks;
    rc3ds_live_restart restart;
    atomic_bool wanted;
    atomic_uint starts;
    bool left_in_the_middle;
    jmp_buf before_main;
} game;

static struct {
    const void *starting_on;
    Handle event;
} gsp;

/* libctru takes an event each time it opens GSP, and never closes it. A program may have 32.
   Without one, libctru's thread for the GPU, which goes before nearly every other, waits
   for nothing and never rests. The last one is of no use to GSP when it opens again. */
Result __wrap_svcCreateEvent(Handle *event, ResetType reset)
{
    bool for_gsp = gsp.starting_on == getThreadLocalStorage();
    if (for_gsp && gsp.event != 0)
        svcCloseHandle(gsp.event);
    Result created = __real_svcCreateEvent(event, reset);
    if (for_gsp)
        gsp.event = R_SUCCEEDED(created) ? *event : 0;
    return created;
}

Result __wrap_gspInit(void)
{
    gsp.starting_on = getThreadLocalStorage();
    Result started = __real_gspInit();
    gsp.starting_on = NULL;
    return started;
}

void ctr_restart_watch(const ctr_restart_hooks *hooks)
{
    game.hooks = *hooks;
}

void ctr_restart_ask(const rc3ds_live_restart *restart)
{
    game.restart = *restart;
    atomic_store(&game.wanted, true);
}

bool ctr_restart_wanted(void)
{
    return atomic_load(&game.wanted);
}

uint32_t ctr_restart_starts(void)
{
    return atomic_load(&game.starts);
}

void ctr_restart_from_here(void)
{
    longjmp(game.before_main, 1);
}

static void close_the_screens(void)
{
    if (C2D_Fini != NULL)
        C2D_Fini();
    if (C3D_Fini != NULL)
        C3D_Fini();
    gfxExit();
}

static void start_over(bool returned)
{
    ctr_frame_start_forget();
    if (returned) {
        __cxa_finalize(&__dso_handle);
    } else {
        game.left_in_the_middle = true;
        close_the_screens();
    }
    game.hooks.between_runs(&game.restart);
    srand(FIRST_RANDOM_SEED);
    for (uint32_t index = 0; index < game.restart.constructor_count; index++)
        ((void (*)(void))game.restart.constructors[index])();
    atomic_store(&game.wanted, false);
}

int __wrap_main(int argc, char **argv)
{
    if (setjmp(game.before_main) != 0)
        start_over(false);
    for (;;) {
        ctr_clock_leave_probe();
        atomic_fetch_add(&game.starts, 1);
        int status = __real_main(argc, argv);
        if (!ctr_restart_wanted())
            return status;
        start_over(true);
    }
}

/* A game may leave through exit() instead of returning from main. */
__attribute__((noreturn)) void __wrap_exit(int status)
{
    if (ctr_on_the_main_thread() && ctr_restart_wanted())
        ctr_restart_from_here();
    if (!game.left_in_the_middle)
        __real_exit(status);
    game.hooks.shut_down();
    _exit(status);
}
