/* What moves, and how. Change a number or a function here and run rc3ds reload:
   the balls stay where they are and go on by the new rules. */
#include "world.h"

#include <rc3ds_game.h>

#include <math.h>

#define GRAVITY 0.08f
#define BOUNCE 1.0f
#define PADDLE_SPEED 5.0f

world the_world;

void world_start(void)
{
    the_world.paddle = SCREEN_WIDTH / 2;
    for (int index = 0; index < BALLS; index++) {
        ball *each = &the_world.balls[index];
        *each = (ball){
            .x = 40.0f + 60.0f * (float)index,
            .y = 40.0f + 12.0f * (float)index,
            .dx = 1.0f + 0.25f * (float)index,
            .radius = 6.0f + 2.0f * (float)index,
        };
        for (int at = 0; at < TRAIL; at++) {
            each->trail_x[at] = each->x;
            each->trail_y[at] = each->y;
        }
    }
    rc3ds_watch_u32("frames", &the_world.frames);
    rc3ds_watch_u32("bounces", &the_world.bounces);
    rc3ds_watch_float("paddle", &the_world.paddle);
}

static void bounce(float *position, float *speed, float low, float high)
{
    if (*position >= low && *position <= high)
        return;
    *position = *position < low ? low : high;
    *speed = -*speed * BOUNCE;
    the_world.bounces++;
}

static void ball_step(ball *each)
{
    u32 slot = the_world.frames % TRAIL;
    each->trail_x[slot] = each->x;
    each->trail_y[slot] = each->y;
    each->dy += GRAVITY;
    each->x += each->dx;
    each->y += each->dy;
    bounce(&each->x, &each->dx, each->radius, SCREEN_WIDTH - each->radius);
    bounce(&each->y, &each->dy, each->radius, SCREEN_HEIGHT - each->radius);
}

static void paddle_step(void)
{
    u32 held = hidKeysHeld();
    if (held & KEY_RIGHT)
        the_world.paddle += PADDLE_SPEED;
    if (held & KEY_LEFT)
        the_world.paddle -= PADDLE_SPEED;
    the_world.paddle = fminf(fmaxf(the_world.paddle, 0.0f), SCREEN_WIDTH);
}

void world_step(void)
{
    for (int index = 0; index < BALLS; index++)
        ball_step(&the_world.balls[index]);
    paddle_step();
    the_world.frames++;
}
