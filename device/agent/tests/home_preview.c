/* Draws the top screen in each state as PPM files, to look at without a console:
   make -C device/agent preview */

#include "rc3ds/home_screen.h"
#include "rc3ds/screen_log.h"

#include <stdio.h>
#include <string.h>

enum { WIDTH = 400, BOTTOM_WIDTH = 320, HEIGHT = 240, PIXEL_SIZE = 3 };

static void save(const rc3ds_canvas *canvas, const char *directory, const char *name)
{
    char path[256];
    snprintf(path, sizeof path, "%s/%s.ppm", directory, name);
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        perror(path);
        return;
    }
    fprintf(file, "P6\n%d %d\n255\n", canvas->width, HEIGHT);
    for (int y = 0; y < HEIGHT; y++) {
        for (int x = 0; x < canvas->width; x++) {
            const uint8_t *pixel =
                canvas->pixels + ((size_t)x * HEIGHT + (size_t)(HEIGHT - 1 - y)) * PIXEL_SIZE;
            uint8_t rgb[PIXEL_SIZE] = {pixel[2], pixel[1], pixel[0]};
            fwrite(rgb, 1, sizeof rgb, file);
        }
    }
    fclose(file);
    printf("wrote %s\n", path);
}

int main(int argc, char **argv)
{
    static uint8_t pixels[WIDTH * HEIGHT * PIXEL_SIZE];
    const char *directory = argc > 1 ? argv[1] : ".";
    rc3ds_canvas canvas = {pixels, WIDTH, HEIGHT};
    rc3ds_home_identity identity = {.address = "192.168.1.64",
                                    .port = 33300,
                                    .build = 380,
                                    .discoverable = true,
                                    .name = "Sergio"};
    struct {
        const char *name;
        rc3ds_home_state state;
    } shots[] = {
        {"waiting", {.status = RC3DS_HOME_WAITING}},
        {"connected", {.status = RC3DS_HOME_CONNECTED}},
        {"pairing", {.status = RC3DS_HOME_PAIRING, .code = 42917, .host = "workstation"}},
        {"installing",
         {.status = RC3DS_HOME_INSTALLING, .title_id = 0x000400000F3D5B00, .percent = 42}},
        {"launching", {.status = RC3DS_HOME_LAUNCHING, .title_id = 0x000400000F3D5B00}},
        {"updating", {.status = RC3DS_HOME_UPDATING, .title_id = 0x000400000F3D5A00}},
        {"updated", {.status = RC3DS_HOME_UPDATED, .connected = true}},
        {"not-listening", {.status = RC3DS_HOME_NOT_LISTENING}},
        {"long-host",
         {.status = RC3DS_HOME_PAIRING,
          .code = 999999,
          .host = "the-workstation-under-the-stairs"}},
    };
    for (size_t index = 0; index < sizeof shots / sizeof shots[0]; index++) {
        rc3ds_home_screen screen = {0};
        memset(pixels, 0, sizeof pixels);
        rc3ds_home_screen_update(&screen, &canvas, &shots[index].state, &identity);
        save(&canvas, directory, shots[index].name);
    }

    rc3ds_canvas bottom = {pixels, BOTTOM_WIDTH, HEIGHT};
    rc3ds_screen_log log = {0};
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:02:11  agent build 380 started");
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:02:15  host connected");
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:02:15  pair with \"workstation\"?");
    rc3ds_screen_log_add(&log, RC3DS_LOG_GOOD, "19:02:19  paired with \"workstation\"");
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:02:31  installing 000400000F3D5B00");
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:02:38  launching 000400000F3D5B00");
    rc3ds_screen_log_add(&log, RC3DS_LOG_BAD, "19:03:02  no host to forget (c8a04c8b)");
    rc3ds_screen_log_add(&log, RC3DS_LOG_NOTE, "19:03:05  host disconnected");
    rc3ds_screen_log_draw(&log, &bottom);
    save(&bottom, directory, "log");
    return 0;
}
