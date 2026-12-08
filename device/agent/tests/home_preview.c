/* Draws the top screen in each state as PPM files, to look at without a console:
   make -C device/agent preview */

#include "rc3ds/home_screen.h"

#include <stdio.h>
#include <string.h>

enum { WIDTH = 400, HEIGHT = 240, PIXEL_SIZE = 3 };

static void save(const rc3ds_canvas *canvas, const char *directory, const char *name)
{
    char path[256];
    snprintf(path, sizeof path, "%s/%s.ppm", directory, name);
    FILE *file = fopen(path, "wb");
    if (file == NULL) {
        perror(path);
        return;
    }
    fprintf(file, "P6\n%d %d\n255\n", WIDTH, HEIGHT);
    for (int y = 0; y < HEIGHT; y++) {
        for (int x = 0; x < WIDTH; x++) {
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
    return 0;
}
