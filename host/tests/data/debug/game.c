/* The game that the debugger tests stop and take back: calls of each kind, a recursion, a
   loop, a table of jumps, floating point, a stretch that must not be stopped in and two ways
   to crash. build.sh compiles it. */
#define APART __attribute__((noinline, noclone))

typedef int (*rule)(int value);

int frames;
int total;
int chosen;
int uses;
int crash_at = -1;
int lost_at = -1;
float height = 100.0f;

APART int aptMainLoop(void)
{
    __asm__ volatile("");
    return 1;
}

APART __attribute__((noreturn)) void abort(void)
{
    for (;;)
        __asm__ volatile("");
}

APART static int twice(int value)
{
    return 2 * value;
}

APART static int thrice(int value)
{
    return 3 * value;
}

rule rules[] = {twice, thrice};

APART int depth(int levels)
{
    if (levels == 0)
        return 0;
    int below = depth(levels - 1);
    total += below;
    return below + 1;
}

APART void add(int *where, int value)
{
    *where += value;
}

APART void choose(int which)
{
    switch (which) {
    case 0:
        chosen += 1;
        break;
    case 1:
        chosen ^= frames;
        break;
    case 2:
        add(&chosen, 5);
        break;
    case 3:
        chosen *= 3;
        break;
    case 4:
        chosen -= total;
        break;
    default:
        chosen = 0;
    }
}

APART void use(void)
{
    __atomic_fetch_add(&uses, 1, __ATOMIC_RELAXED);
}

APART void frame(void)
{
    frames++;
    use();
    for (int index = 0; index < 4; index++)
        total += rules[index & 1](index);
    add(&total, depth(3));
    choose(frames % 6);
    height = height * 0.75f + (float)chosen;
    if (frames == crash_at)
        abort();
    if (frames == lost_at)
        add(0, 1);
}

int main(void)
{
    while (aptMainLoop())
        frame();
    return total;
}
