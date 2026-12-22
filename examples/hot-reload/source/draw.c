/* What it looks like. Colours, shapes and texts can all change while the game runs. */
#include "draw.h"

#include "world.h"

#include <citro2d.h>

#include <stdio.h>

#define TITLE "Change me while I run"

#define RGB(rgb) (0xff000000u | ((rgb) & 0xff) << 16 | ((rgb) & 0xff00) | (rgb) >> 16)

static const u32 background = RGB(0x10121c);
static const u32 colors[] = {RGB(0xff5d5d), RGB(0xffb347), RGB(0x5dd39e), RGB(0x4db8ff)};

static C3D_RenderTarget *top;
static PrintConsole bottom;

void draw_start(void)
{
    gfxInitDefault();
    C3D_Init(C3D_DEFAULT_CMDBUF_SIZE);
    C2D_Init(C2D_DEFAULT_MAX_OBJECTS);
    C2D_Prepare();
    top = C2D_CreateScreenTarget(GFX_TOP, GFX_LEFT);
    consoleInit(GFX_BOTTOM, &bottom);
}

static u32 faded(u32 color, float amount)
{
    return (color & 0x00ffffff) | (u32)(amount * 255.0f) << 24;
}

static void draw_ball(const ball *each, u32 color)
{
    for (u32 age = TRAIL; age > 0; age--) {
        u32 slot = (the_world.frames - age) % TRAIL;
        float left = 1.0f - (float)age / TRAIL;
        C2D_DrawCircleSolid(each->trail_x[slot], each->trail_y[slot], 0.0f, each->radius * left,
                            faded(color, left * 0.3f));
    }
    C2D_DrawCircleSolid(each->x, each->y, 0.0f, each->radius, color);
}

static void draw_paddle(void)
{
    C2D_DrawRectSolid(the_world.paddle - 30.0f, SCREEN_HEIGHT - 8.0f, 0.0f, 60.0f, 4.0f,
                      RGB(0xffffff));
}

static void draw_texts(void)
{
    printf("\x1b[2;2H" TITLE);
    printf("\x1b[5;2Hframes  %lu\x1b[6;2Hbounces %lu", (unsigned long)the_world.frames,
           (unsigned long)the_world.bounces);
}

void draw_frame(void)
{
    C3D_FrameBegin(C3D_FRAME_SYNCDRAW);
    C2D_TargetClear(top, background);
    C2D_SceneBegin(top);
    for (u32 index = 0; index < BALLS; index++)
        draw_ball(&the_world.balls[index], colors[index % (sizeof colors / sizeof *colors)]);
    draw_paddle();
    C3D_FrameEnd(0);
    draw_texts();
}

void draw_stop(void)
{
    C2D_Fini();
    C3D_Fini();
    gfxExit();
}
