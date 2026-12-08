#ifndef RC3DS_SCREEN_LOG_H
#define RC3DS_SCREEN_LOG_H

#include "rc3ds/canvas.h"

#include <stdbool.h>
#include <stddef.h>

#define RC3DS_LOG_LINE_COUNT 11
#define RC3DS_LOG_LINE_CAPACITY 64

typedef enum {
    RC3DS_LOG_NOTE,
    RC3DS_LOG_GOOD,
    RC3DS_LOG_BAD,
} rc3ds_log_tone;

typedef struct {
    rc3ds_log_tone tone;
    char text[RC3DS_LOG_LINE_CAPACITY];
} rc3ds_log_line;

/* The bottom screen: the keys the agent answers to, then its last lines, the newest at
   the bottom. */
typedef struct {
    rc3ds_log_line lines[RC3DS_LOG_LINE_COUNT];
    size_t count;
    size_t first;
    bool changed;
    bool drawn;
} rc3ds_screen_log;

/* Adds a line, dropping the oldest once the screen is full. */
void rc3ds_screen_log_add(rc3ds_screen_log *log, rc3ds_log_tone tone, const char *format, ...)
    __attribute__((format(printf, 3, 4)));

/* Draws the whole screen the first time, then only the lines and only when one was
   added. Returns whether any pixel was written. */
bool rc3ds_screen_log_draw(rc3ds_screen_log *log, rc3ds_canvas *canvas);

#endif
