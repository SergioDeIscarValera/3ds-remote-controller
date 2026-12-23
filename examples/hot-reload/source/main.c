/* A game to change while it runs: see world.c and draw.c. The loop below keeps
   running from the first build to the last, so what may change is in functions
   it calls. */
#include "draw.h"
#include "world.h"

#include <3ds.h>

int main(void)
{
    draw_start();
    world_start();
    while (aptMainLoop()) {
        hidScanInput();
        if (hidKeysDown() & KEY_START)
            break;
        world_step();
        draw_frame();
    }
    draw_stop();
    return 0;
}
