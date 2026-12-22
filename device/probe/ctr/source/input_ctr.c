#include "input_ctr.h"

#include "recording_ctr.h"

#include <3ds.h>

_Static_assert(RC3DS_KEY_TOUCH == KEY_TOUCH, "the merge reads libctru's touch bit");
_Static_assert(RC3DS_KEY_CPAD_RIGHT == KEY_CPAD_RIGHT, "the merge sets libctru's circle pad bits");
_Static_assert(RC3DS_KEY_CPAD_LEFT == KEY_CPAD_LEFT, "the merge sets libctru's circle pad bits");
_Static_assert(RC3DS_KEY_CPAD_UP == KEY_CPAD_UP, "the merge sets libctru's circle pad bits");
_Static_assert(RC3DS_KEY_CPAD_DOWN == (u32)KEY_CPAD_DOWN,
               "the merge sets libctru's circle pad bits");

void __real_hidScanInput(void);
u32 __real_hidKeysHeld(void);
void __real_hidTouchRead(touchPosition *pos);
void __real_hidCircleRead(circlePosition *pos);
void __real_hidSetRepeatParameters(u32 delay, u32 interval);

static rc3ds_input input;
static LightLock guard;

static void lock(void *context)
{
    LightLock_Lock(context);
}

static void unlock(void *context)
{
    LightLock_Unlock(context);
}

__attribute__((constructor)) static void prepare_input(void)
{
    LightLock_Init(&guard);
    rc3ds_input_init(&input, (rc3ds_lock){lock, unlock, &guard});
}

rc3ds_input *ctr_input(void)
{
    return &input;
}

void __wrap_hidScanInput(void)
{
    touchPosition touch;
    circlePosition circle;

    __real_hidScanInput();
    __real_hidTouchRead(&touch);
    __real_hidCircleRead(&circle);
    rc3ds_pad real = {
        .held = __real_hidKeysHeld(),
        .touch_x = touch.px,
        .touch_y = touch.py,
        .circle_x = circle.dx,
        .circle_y = circle.dy,
    };
    ctr_recording_scan(&input, &real);
}

u32 __wrap_hidKeysHeld(void)
{
    return rc3ds_input_pad(&input)->held;
}

u32 __wrap_hidKeysDown(void)
{
    return rc3ds_input_down(&input);
}

u32 __wrap_hidKeysUp(void)
{
    return rc3ds_input_up(&input);
}

u32 __wrap_hidKeysDownRepeat(void)
{
    return rc3ds_input_take_repeat(&input);
}

void __wrap_hidTouchRead(touchPosition *pos)
{
    if (pos == NULL)
        return;
    pos->px = rc3ds_input_pad(&input)->touch_x;
    pos->py = rc3ds_input_pad(&input)->touch_y;
}

void __wrap_hidCircleRead(circlePosition *pos)
{
    if (pos == NULL)
        return;
    pos->dx = rc3ds_input_pad(&input)->circle_x;
    pos->dy = rc3ds_input_pad(&input)->circle_y;
}

void __wrap_hidSetRepeatParameters(u32 delay, u32 interval)
{
    __real_hidSetRepeatParameters(delay, interval);
    rc3ds_input_set_repeat(&input, delay, interval);
}
