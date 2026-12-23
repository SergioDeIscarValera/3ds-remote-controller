#include "check.h"
#include "rc3ds/screen_stripes.h"

#include <string.h>

enum {
    HEIGHT = 32,
    TOP_WIDTH = 40,
    BOTTOM_WIDTH = 24,
    TOP_PITCH = HEIGHT * 3,
    BOTTOM_PITCH = HEIGHT * 2,
    TOP_STRIPE = TOP_PITCH * RC3DS_STRIPE_WIDTH,
    BOTTOM_STRIPE = BOTTOM_PITCH * RC3DS_STRIPE_WIDTH,
    TOP_SIZE = TOP_PITCH * TOP_WIDTH,
    BOTTOM_SIZE = BOTTOM_PITCH * BOTTOM_WIDTH,
    PADDING = 16,
};

static _Alignas(uint32_t) uint8_t top[(TOP_PITCH + PADDING) * TOP_WIDTH];
static _Alignas(uint32_t) uint8_t bottom[BOTTOM_SIZE];
static _Alignas(uint32_t) uint8_t taken[TOP_SIZE + BOTTOM_SIZE];
static rc3ds_screen_stripes stripes;
static rc3ds_screens shown;

static void start(void)
{
    for (size_t index = 0; index < sizeof top; index++)
        top[index] = (uint8_t)(index * 7 + index / 96);
    for (size_t index = 0; index < sizeof bottom; index++)
        bottom[index] = (uint8_t)(index * 5 + index / 64);
    memset(&stripes, 0, sizeof stripes);
    shown = (rc3ds_screens){
        .top = {top, TOP_PITCH, TOP_WIDTH, HEIGHT, RC3DS_PIXEL_FORMAT_BGR8},
        .bottom = {bottom, BOTTOM_PITCH, BOTTOM_WIDTH, HEIGHT, RC3DS_PIXEL_FORMAT_RGB565},
    };
}

static rc3ds_changed_stripes take(uint32_t since)
{
    rc3ds_changed_stripes changed;
    memset(taken, 0, sizeof taken);
    rc3ds_screen_stripes_take(&stripes, &shown, since, taken, &changed);
    return changed;
}

static bool is_everything(const rc3ds_changed_stripes *changed)
{
    return changed->mask_size == 1 && changed->mask[0] == 0xFF && changed->top_size == TOP_SIZE &&
           changed->bottom_size == BOTTOM_SIZE;
}

static void the_first_picture_has_all_stripes(void)
{
    start();

    rc3ds_changed_stripes changed = take(0);

    CHECK(is_everything(&changed) && stripes.picture != 0);
    CHECK(memcmp(taken, top, TOP_SIZE) == 0 && memcmp(taken + TOP_SIZE, bottom, BOTTOM_SIZE) == 0);
}

static void the_next_has_those_that_changed(void)
{
    start();
    take(0);
    uint32_t first = stripes.picture;
    top[TOP_STRIPE * 3 + 5]++;
    bottom[BOTTOM_STRIPE * 2 - 1]++;

    rc3ds_changed_stripes changed = take(first);

    CHECK(changed.mask_size == 1 && changed.mask[0] == (1u << 3 | 1u << (5 + 1)));
    CHECK(changed.top_size == TOP_STRIPE && changed.bottom_size == BOTTOM_STRIPE);
    CHECK(memcmp(taken, top + TOP_STRIPE * 3, TOP_STRIPE) == 0);
    CHECK(memcmp(taken + TOP_STRIPE, bottom + BOTTOM_STRIPE, BOTTOM_STRIPE) == 0);

    uint32_t second = stripes.picture;
    CHECK(second != first);

    changed = take(second);
    CHECK(changed.mask[0] == 0 && changed.top_size == 0 && changed.bottom_size == 0);
    CHECK(stripes.picture == second);
}

static void a_host_without_the_last_picture_gets_all_stripes(void)
{
    start();
    take(0);
    uint32_t first = stripes.picture;
    top[0]++;
    take(first);

    rc3ds_changed_stripes changed = take(first);
    CHECK(is_everything(&changed));
    changed = take(0);
    CHECK(is_everything(&changed));
    changed = take(stripes.picture);
    CHECK(changed.mask[0] == 0);
}

static void screens_of_another_kind_come_whole(void)
{
    start();
    take(0);
    shown.bottom.format = RC3DS_PIXEL_FORMAT_RGBA4;

    rc3ds_changed_stripes changed = take(stripes.picture);

    CHECK(is_everything(&changed));
}

static void padding_is_left_out(void)
{
    start();
    shown.top.pitch = TOP_PITCH + PADDING;
    take(0);

    rc3ds_changed_stripes changed = take(stripes.picture);

    CHECK(changed.mask[0] == 0x1F && changed.top_size == TOP_SIZE && changed.bottom_size == 0);
    for (uint32_t column = 0; column < TOP_WIDTH; column++)
        CHECK(memcmp(taken + column * TOP_PITCH, top + column * shown.top.pitch, TOP_PITCH) == 0);
}

int main(void)
{
    RUN(the_first_picture_has_all_stripes);
    RUN(the_next_has_those_that_changed);
    RUN(a_host_without_the_last_picture_gets_all_stripes);
    RUN(screens_of_another_kind_come_whole);
    RUN(padding_is_left_out);
    return check_failures == 0 ? 0 : 1;
}
