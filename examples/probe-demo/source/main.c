/* A game that links the probe: the probe arrives through probe.mk in the Makefile,
   and the game tells it a few values through rc3ds_game.h. */
#include <3ds.h>
#include <rc3ds_game.h>

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

#define FRAMES_PER_SECOND 60
#define BUSY_TICKS (SYSCLOCK_ARM11 / 200)
#define CIRCLE_DEADZONE 15

/* Spends 5 ms of CPU each frame while on, so the probe's metrics have a load to show. */
static void spend_cpu(bool *busy)
{
    if (hidKeysDown() & KEY_X)
        *busy = !*busy;
    if (!*busy)
        return;
    u64 until = svcGetSystemTick() + BUSY_TICKS;
    while (svcGetSystemTick() < until)
        ;
}

/* Crashes the way games do, so the probe has something to report. */
static void crash_on_request(u32 frame)
{
    u32 pressed = hidKeysDown();
    if (pressed & KEY_SELECT)
        *(volatile u32 *)NULL = frame;
    if (pressed & KEY_Y)
        assert(frame == 0);
}

/* The pad reads a few units off centre at rest, differently on each console, so
   the output, and screenshots of it, would differ between consoles without this. */
static int outside_deadzone(s16 offset)
{
    return abs(offset) < CIRCLE_DEADZONE ? 0 : offset;
}

static void report_input(u32 frame)
{
    u32 pressed = hidKeysDown();
    u32 released = hidKeysUp();
    touchPosition touch;
    circlePosition circle;

    if (pressed == 0 && released == 0)
        return;
    hidTouchRead(&touch);
    hidCircleRead(&circle);
    printf("frame %lu pressed %08lx released %08lx touch %u,%u circle %d,%d\n",
           (unsigned long)frame, (unsigned long)pressed, (unsigned long)released, touch.px,
           touch.py, outside_deadzone(circle.dx), outside_deadzone(circle.dy));
}

/* "title" until A is first pressed, then "playing". */
static void play(s32 *a_presses, char *scene, size_t capacity)
{
    if (!(hidKeysDown() & KEY_A))
        return;
    (*a_presses)++;
    snprintf(scene, capacity, "playing");
}

int main(void)
{
    u32 frame = 0;
    bool busy = false;
    s32 a_presses = 0;
    char scene[8] = "title";

    rc3ds_watch_u32("frames", &frame);
    rc3ds_watch_i32("a_presses", &a_presses);
    rc3ds_watch_bool("busy", &busy);
    rc3ds_watch_text("scene", scene, sizeof scene);

    gfxInitDefault();
    consoleInit(GFX_TOP, NULL);
    printf("rc3ds probe demo\n\nSTART exits, SELECT crashes, Y fails an assert,\nX adds 5 ms of "
           "CPU work per frame\n\n");

    while (aptMainLoop()) {
        hidScanInput();
        report_input(frame);
        crash_on_request(frame);
        spend_cpu(&busy);
        play(&a_presses, scene, sizeof scene);
        if (hidKeysDown() & KEY_START)
            break;
        if (++frame % FRAMES_PER_SECOND == 0)
            printf("second %lu\n", (unsigned long)(frame / FRAMES_PER_SECOND));
        gfxFlushBuffers();
        gfxSwapBuffers();
        gspWaitForVBlank();
    }

    gfxExit();
    return 0;
}
