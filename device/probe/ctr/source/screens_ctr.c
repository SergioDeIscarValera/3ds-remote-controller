#include "screens_ctr.h"

#include <3ds.h>

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#define HEIGHT 240
#define TOP_WIDTH 400
#define WIDE_TOP_WIDTH 800
#define BOTTOM_WIDTH 320
#define FORMAT_MASK 0x7u
#define LARGEST_PIXEL 4u
#define HANDOFF_TIMEOUT_NS 100000000LL
#define SCREEN_NOT_MAPPED MAKERESULT(RL_PERMANENT, RS_NOTFOUND, RM_APPLICATION, RD_NOT_FOUND)
#define NO_MEMORY MAKERESULT(RL_PERMANENT, RS_OUTOFRESOURCE, RM_APPLICATION, RD_OUT_OF_MEMORY)

enum { IDLE, WANTED, COPYING };

static struct {
    atomic_int handoff;
    LightEvent copied;
    Result result;
    uint8_t *pixels;
    size_t capacity;
    rc3ds_screenshot taken;
} screens;

static u32 pixel_size(u32 format)
{
    switch (format) {
    case GSP_RGBA8_OES:
        return 4;
    case GSP_BGR8_OES:
        return 3;
    default:
        return 2;
    }
}

static bool is_readable(const void *start, size_t size)
{
    MemInfo memory;
    PageInfo page;
    u32 address = (u32)start;

    if (R_FAILED(svcQueryMemory(&memory, &page, address)) || (memory.perm & MEMPERM_READ) == 0)
        return false;
    return address + size <= memory.base_addr + memory.size;
}

/* Copies one screen column by column, dropping any padding between columns. */
static Result copy_screen(const GSPGPU_CaptureInfoEntry *screen, u32 width, uint8_t *out)
{
    const uint8_t *source = (const uint8_t *)screen->framebuf0_vaddr;
    u32 column_size = HEIGHT * pixel_size(screen->format & FORMAT_MASK);
    u32 pitch = screen->framebuf_widthbytesize;
    size_t span = (size_t)pitch * (width - 1u) + column_size;

    if (pitch < column_size || !is_readable(source, span))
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

static bool reserve(size_t size)
{
    if (size <= screens.capacity)
        return true;
    uint8_t *grown = realloc(screens.pixels, size);
    if (grown == NULL)
        return false;
    screens.pixels = grown;
    screens.capacity = size;
    return true;
}

static Result copy_screens(void)
{
    GSPGPU_CaptureInfo shown;
    Result result = GSPGPU_ImportDisplayCaptureInfo(&shown);
    if (R_FAILED(result))
        return result;

    const GSPGPU_CaptureInfoEntry *top = &shown.screencapture[GFX_TOP];
    const GSPGPU_CaptureInfoEntry *bottom = &shown.screencapture[GFX_BOTTOM];
    rc3ds_screenshot_response *layout = &screens.taken.layout;
    layout->top_format = (uint8_t)(top->format & FORMAT_MASK);
    layout->top_width = gfxIsWide() ? WIDE_TOP_WIDTH : TOP_WIDTH;
    layout->bottom_format = (uint8_t)(bottom->format & FORMAT_MASK);
    layout->bottom_width = BOTTOM_WIDTH;
    layout->height = HEIGHT;
    size_t top_size = (size_t)layout->top_width * HEIGHT * pixel_size(layout->top_format);
    size_t bottom_size = (size_t)BOTTOM_WIDTH * HEIGHT * pixel_size(layout->bottom_format);
    layout->size = (uint32_t)(top_size + bottom_size);

    if (!reserve((size_t)WIDE_TOP_WIDTH * HEIGHT * LARGEST_PIXEL +
                 (size_t)BOTTOM_WIDTH * HEIGHT * LARGEST_PIXEL))
        return NO_MEMORY;
    result = copy_screen(top, layout->top_width, screens.pixels);
    if (R_SUCCEEDED(result))
        result = copy_screen(bottom, BOTTOM_WIDTH, screens.pixels + top_size);
    screens.taken.pixels = screens.pixels;
    return result;
}

void ctr_screens_init(void)
{
    atomic_init(&screens.handoff, IDLE);
    LightEvent_Init(&screens.copied, RESET_ONESHOT);
}

void ctr_screens_between_frames(void)
{
    int wanted = WANTED;
    if (!atomic_compare_exchange_strong(&screens.handoff, &wanted, COPYING))
        return;
    screens.result = copy_screens();
    screens.taken.layout.between_frames = 1;
    atomic_store(&screens.handoff, IDLE);
    LightEvent_Signal(&screens.copied);
}

uint32_t ctr_screens_capture(void *context, rc3ds_screenshot *out)
{
    (void)context;
    LightEvent_Clear(&screens.copied);
    atomic_store(&screens.handoff, WANTED);
    if (LightEvent_WaitTimeout(&screens.copied, HANDOFF_TIMEOUT_NS) != 0) {
        int wanted = WANTED;
        if (atomic_compare_exchange_strong(&screens.handoff, &wanted, IDLE)) {
            screens.result = copy_screens();
            screens.taken.layout.between_frames = 0;
        } else {
            LightEvent_Wait(&screens.copied);
        }
    }
    *out = screens.taken;
    return (uint32_t)screens.result;
}
