// Code whose lines are not trivial to tell: calls inlined into others, some of them from
// another file, a function in two pieces, methods, a lambda and a function in assembly.
// build.sh compiles it.
#include "math.h"

#define APART __attribute__((noinline))

int total;
int lives = 3;

namespace game {
namespace {
inline int nudged(int value)
{
    return halved(value) + total;
}
} // namespace

struct Ball {
    int x;
    int speed;

    APART void step()
    {
        x += nudged(speed);
        if (x > most)
            bounce();
    }

    void bounce()
    {
        speed = -speed;
        x = clamped(x, most);
    }

    static const int most = 400;
};

APART __attribute__((cold)) void lose(int value)
{
    lives -= clamped(value, 1);
}

APART int play(Ball *balls, int count)
{
    int moved = 0;
    auto add = [&](int value) { moved += halved(value) * 3; };
    for (int each = 0; each < count; each++) {
        balls[each].step();
        add(balls[each].x);
        if (__builtin_expect(balls[each].x < 0, 0)) {
            lose(balls[each].x);
            balls[each].bounce();
        }
    }
    return moved;
}
} // namespace game

__asm__(".text\n"
        ".global counted\n"
        ".type counted, %function\n"
        "counted:\n"
        "    add r0, r0, #1\n"
        "    bx lr\n"
        ".size counted, . - counted\n");

extern "C" int counted(int value);

int main()
{
    static game::Ball balls[4];
    for (int frame = 0; frame < 9; frame++)
        total += counted(game::play(balls, 4));
    return total;
}
