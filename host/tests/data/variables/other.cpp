// Has variables with the names of some in game.cpp, which are static there or to a function.
#include <stdint.h>

static uint16_t tiles[2] = {7, 8};

int again(int by) {
    static int count = 3;
    count += by + tiles[1];
    return count;
}
