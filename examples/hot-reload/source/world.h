#ifndef WORLD_H
#define WORLD_H

#include <3ds.h>

#define SCREEN_WIDTH 400.0f
#define SCREEN_HEIGHT 240.0f
#define BALLS 6
#define TRAIL 24

typedef struct {
    float x, y;
    float dx, dy;
    float radius;
    float trail_x[TRAIL], trail_y[TRAIL];
} ball;

typedef struct {
    u32 frames;
    u32 bounces;
    float paddle;
    ball balls[BALLS];
} world;

extern world the_world;

void world_start(void);
void world_step(void);

#endif
