/* A game that links the probe and knows nothing about it: the probe arrives through
   probe.mk in the Makefile. */
#include <3ds.h>

#include <stdio.h>

#define FRAMES_PER_SECOND 60

int main(void)
{
    u32 frame = 0;

    gfxInitDefault();
    consoleInit(GFX_TOP, NULL);
    printf("rc3ds probe demo\n\nSTART exits\n\n");

    while (aptMainLoop()) {
        hidScanInput();
        if (hidKeysDown() & KEY_START)
            break;
        if (++frame % FRAMES_PER_SECOND == 0)
            printf("\rsecond %lu", (unsigned long)(frame / FRAMES_PER_SECOND));
        gfxFlushBuffers();
        gfxSwapBuffers();
        gspWaitForVBlank();
    }

    gfxExit();
    return 0;
}
