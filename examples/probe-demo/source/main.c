/* A game that links the probe and knows nothing about it: the probe arrives through
   probe.mk in the Makefile. */
#include <3ds.h>

#include <assert.h>
#include <stdio.h>

#define FRAMES_PER_SECOND 60

/* Crashes the way games do, so the probe has something to report. */
static void crash_on_request(u32 frame)
{
    u32 pressed = hidKeysDown();
    if (pressed & KEY_SELECT)
        *(volatile u32 *)NULL = frame;
    if (pressed & KEY_Y)
        assert(frame == 0);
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
           touch.py, circle.dx, circle.dy);
}

int main(void)
{
    u32 frame = 0;

    gfxInitDefault();
    consoleInit(GFX_TOP, NULL);
    printf("rc3ds probe demo\n\nSTART exits, SELECT crashes, Y fails an assert\n\n");

    while (aptMainLoop()) {
        hidScanInput();
        report_input(frame);
        crash_on_request(frame);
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
