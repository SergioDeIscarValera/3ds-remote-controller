#include "rc3ds/ctr_screens.h"

#include "rc3ds/ctr_memory.h"

#include <3ds.h>

#include <stdlib.h>
#include <string.h>

#define HEIGHT 240
#define TOP_WIDTH 400
#define WIDE_TOP_WIDTH 800
#define BOTTOM_WIDTH 320
#define FORMAT_MASK 0x7u
#define SCREEN_NOT_MAPPED MAKERESULT(RL_PERMANENT, RS_NOTFOUND, RM_APPLICATION, RD_NOT_FOUND)
#define NO_MEMORY MAKERESULT(RL_PERMANENT, RS_OUTOFRESOURCE, RM_APPLICATION, RD_OUT_OF_MEMORY)
#define UNKNOWN_FORMAT MAKERESULT(RL_PERMANENT, RS_NOTSUPPORTED, RM_APPLICATION, RD_NOT_IMPLEMENTED)

/* Copies one screen column by column, dropping any padding between columns. */
static Result copy_screen(const GSPGPU_CaptureInfoEntry *screen, u32 width, uint8_t *out)
{
    const uint8_t *source = (const uint8_t *)screen->framebuf0_vaddr;
    u32 column_size = HEIGHT * rc3ds_pixel_size((uint8_t)(screen->format & FORMAT_MASK));
    u32 pitch = screen->framebuf_widthbytesize;
    size_t span = (size_t)pitch * (width - 1u) + column_size;

    if (pitch < column_size || rc3ds_readable_size(source, span) != span)
        return SCREEN_NOT_MAPPED;
    GSPGPU_InvalidateDataCache(source, span);
    if (pitch == column_size) {
        memcpy(out, source, span);
        return 0;
    }
    for (u32 column = 0; column < width; column++)
        memcpy(out + (size_t)column * column_size, source + (size_t)column * pitch, column_size);
    return 0;
}

static bool reserve(rc3ds_screen_copy *copy, size_t size)
{
    if (size <= copy->capacity)
        return true;
    uint8_t *grown = realloc(copy->pixels, size);
    if (grown == NULL)
        return false;
    copy->pixels = grown;
    copy->capacity = size;
    return true;
}

uint32_t rc3ds_copy_screens(rc3ds_screen_copy *copy)
{
    GSPGPU_CaptureInfo shown;
    Result result = GSPGPU_ImportDisplayCaptureInfo(&shown);
    if (R_FAILED(result))
        return (uint32_t)result;

    const GSPGPU_CaptureInfoEntry *top = &shown.screencapture[GFX_TOP];
    const GSPGPU_CaptureInfoEntry *bottom = &shown.screencapture[GFX_BOTTOM];
    rc3ds_screenshot_response *layout = &copy->taken.layout;
    layout->top_format = (uint8_t)(top->format & FORMAT_MASK);
    layout->top_width = gfxIsWide() ? WIDE_TOP_WIDTH : TOP_WIDTH;
    layout->bottom_format = (uint8_t)(bottom->format & FORMAT_MASK);
    layout->bottom_width = BOTTOM_WIDTH;
    layout->height = HEIGHT;
    layout->encoding = RC3DS_SCREENSHOT_ENCODING_RAW;
    if (rc3ds_pixel_size(layout->top_format) == 0 || rc3ds_pixel_size(layout->bottom_format) == 0)
        return (uint32_t)UNKNOWN_FORMAT;
    size_t top_size = rc3ds_top_screen_size(layout);
    size_t bottom_size = (size_t)BOTTOM_WIDTH * HEIGHT * rc3ds_pixel_size(layout->bottom_format);
    layout->size = (uint32_t)(top_size + bottom_size);

    if (!reserve(copy, layout->size))
        return (uint32_t)NO_MEMORY;
    result = copy_screen(top, layout->top_width, copy->pixels);
    if (R_SUCCEEDED(result))
        result = copy_screen(bottom, BOTTOM_WIDTH, copy->pixels + top_size);
    copy->taken.pixels = copy->pixels;
    return (uint32_t)result;
}
