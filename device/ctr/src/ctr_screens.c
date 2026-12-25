#include "rc3ds/ctr_screens.h"

#include "rc3ds/ctr_memory.h"

#define HEIGHT 240
#define TOP_WIDTH 400
#define WIDE_TOP_WIDTH 800
#define BOTTOM_WIDTH 320
#define FORMAT_MASK 0x7u
#define FLUSHED_AT_ONCE 0x4000u
#define SCREEN_NOT_MAPPED MAKERESULT(RL_PERMANENT, RS_NOTFOUND, RM_APPLICATION, RD_NOT_FOUND)

static uint16_t width_of(gfxScreen_t screen)
{
    if (screen == GFX_BOTTOM)
        return BOTTOM_WIDTH;
    return gfxIsWide() ? WIDE_TOP_WIDTH : TOP_WIDTH;
}

static rc3ds_screen described(const GSPGPU_CaptureInfoEntry *screen, uint16_t width)
{
    return (rc3ds_screen){
        .pixels = (const uint8_t *)screen->framebuf0_vaddr,
        .pitch = screen->framebuf_widthbytesize,
        .width = width,
        .height = HEIGHT,
        .format = (uint8_t)(screen->format & FORMAT_MASK),
    };
}

/* No thread runs while the system flushes, however urgent. */
static void flush_bit_by_bit(const uint8_t *pixels, uint32_t size)
{
    for (uint32_t at = 0; at < size; at += FLUSHED_AT_ONCE)
        GSPGPU_FlushDataCache(pixels + at,
                              size - at < FLUSHED_AT_ONCE ? size - at : FLUSHED_AT_ONCE);
}

/* Has the processor read what the GPU drew, and keeps what it is drawing itself. Returns false
   when the screen cannot be read. */
static bool refresh(const rc3ds_screen *screen, bool between_frames)
{
    uint32_t column_size = rc3ds_screen_column_size(screen);
    uint32_t span = screen->pitch * (screen->width - 1u) + column_size;
    if (screen->pitch < column_size || rc3ds_readable_size(screen->pixels, span) != span)
        return false;
    if (between_frames)
        GSPGPU_InvalidateDataCache(screen->pixels, span);
    else
        flush_bit_by_bit(screen->pixels, span);
    return true;
}

uint32_t rc3ds_show_framebuffers(const GSPGPU_CaptureInfo *framebuffers, rc3ds_screens_reader read,
                                 void *reader, bool between_frames)
{
    rc3ds_screens shown = {
        .top = described(&framebuffers->screencapture[GFX_TOP], width_of(GFX_TOP)),
        .bottom = described(&framebuffers->screencapture[GFX_BOTTOM], width_of(GFX_BOTTOM)),
        .between_frames = between_frames,
    };
    if (!refresh(&shown.top, between_frames) || !refresh(&shown.bottom, between_frames))
        return (uint32_t)SCREEN_NOT_MAPPED;
    read(reader, &shown);
    return 0;
}

bool rc3ds_look_at_framebuffer(const GSPGPU_CaptureInfoEntry *framebuffer, gfxScreen_t screen,
                               rc3ds_screen *picture)
{
    *picture = described(framebuffer, width_of(screen));
    return refresh(picture, false);
}

uint32_t rc3ds_show_screens(rc3ds_screens_reader read, void *reader, bool between_frames)
{
    GSPGPU_CaptureInfo displayed;
    Result result = GSPGPU_ImportDisplayCaptureInfo(&displayed);
    if (R_FAILED(result))
        return (uint32_t)result;
    return rc3ds_show_framebuffers(&displayed, read, reader, between_frames);
}
