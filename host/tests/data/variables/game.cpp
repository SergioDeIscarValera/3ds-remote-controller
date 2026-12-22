// A game with a variable of every kind that rc3ds peek and poke know. LATER adds one.
#include <stdint.h>

enum class Mood : uint8_t { CALM, ANGRY = 3 };

struct Point {
    float x;
    float y;
};

struct Player {
    char name[12];
    Point position;
    Mood mood;
    bool alive;
    int8_t lives;
    unsigned level : 5;
    unsigned coins : 11;
    union {
        uint32_t whole;
        uint8_t part[4];
    };
    Player *next;
};

namespace world {
double time = 1.5;
Player players[2] = {
    {"Ana", {1.25f, -2.0f}, Mood::ANGRY, true, -1, 7, 1000, {0x04030201}, &players[1]},
    {"Bo", {0.0f, 8.0f}, Mood::CALM, false, 3, 1, 2, {5}, nullptr},
};
} // namespace world

#ifdef LATER
float gravity = 0.5f;
#endif

static uint16_t tiles[2][3] = {{1, 2, 3}, {4, 5, 6}};
Player *leader = &world::players[0];
const char *title = "Hot \"reload\"";
extern const int limit = 99;
uint64_t big = 1ull << 40;
char initial = 'R';

int update(int by) {
    static int count = 10;
    count += by + tiles[1][2];
#ifdef LATER
    count += static_cast<int>(gravity * 2);
#endif
    return count;
}

extern "C" int main(void) {
    world::time += update(limit) + big + initial + title[0];
    return leader->next != nullptr;
}
