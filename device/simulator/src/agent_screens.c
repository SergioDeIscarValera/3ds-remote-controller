#include "agent_screens.h"

enum {
    HEIGHT = 240,
    TOP_WIDTH = 400,
    BOTTOM_WIDTH = 320,
    PIXEL_SIZE = 3,
    TOP_BYTES = TOP_WIDTH * HEIGHT * PIXEL_SIZE,
    BOTTOM_BYTES = BOTTOM_WIDTH * HEIGHT * PIXEL_SIZE,
};

uint32_t agent_screens_show(agent_screens *screens, rc3ds_screens_reader read, void *reader)
{
    static uint8_t pixels[TOP_BYTES + BOTTOM_BYTES];
    rc3ds_canvas top = {pixels, TOP_WIDTH, HEIGHT};
    rc3ds_canvas bottom = {pixels + TOP_BYTES, BOTTOM_WIDTH, HEIGHT};
    rc3ds_home_screen home = {0};

    bool updated = false;
    rc3ds_home_state state = rc3ds_home_state_of(screens->agent, true, true, 0, &updated);
    rc3ds_home_screen_update(&home, &top, &state, &screens->identity);
    screens->log.drawn = false;
    rc3ds_screen_log_draw(&screens->log, &bottom);

    const uint8_t format = RC3DS_PIXEL_FORMAT_BGR8;
    const uint32_t pitch = HEIGHT * PIXEL_SIZE;
    read(reader, &(rc3ds_screens){
                     .top = {pixels, pitch, TOP_WIDTH, HEIGHT, format},
                     .bottom = {pixels + TOP_BYTES, pitch, BOTTOM_WIDTH, HEIGHT, format},
                     .between_frames = true,
                 });
    return 0;
}
