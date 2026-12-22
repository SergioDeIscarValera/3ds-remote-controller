/* The game the reload tests change while it runs. build.sh compiles it once for each
   set of changes, which the macros below turn on. */
typedef int (*rule)(int value);

#ifdef CHANGED
#define FACTOR 3
#define SPEED 5
#define LIVES 9
#define TITLE "second"
#define PRIZES {10, 20, 30}
#define LEVELS {5, 6, 7, 8, 9}
#else
#define FACTOR 2
#define SPEED 3
#define LIVES 4
#define TITLE "first"
#define PRIZES {1, 2, 3}
#define LEVELS {5, 6, 7}
#endif

#ifdef WIDER
long long score;
#else
int score;
#endif
int speed = SPEED;
int lives = LIVES;
const char *title = TITLE;
rule current;

const int prizes[3] = PRIZES;
const int levels[] = LEVELS;

int twice(int value)
{
    return FACTOR * value;
}

#ifdef CHANGED
/* Only the changed game has this function, its count and its limit. */
int extra(int value)
{
    static int uses = 7;
    static const int limits[] = {100, 1000};
    uses++;
    return value + uses + limits[value & 1];
}

void take_extra(void)
{
    current = extra;
}
#else
void take_extra(void)
{
}
#endif

int prize(int index)
{
    return prizes[index];
}

int last_level(void)
{
    return levels[sizeof levels / sizeof *levels - 1];
}

const int *all_levels(void)
{
    return levels;
}

const char *greeting(void)
{
    return "hello from the " TITLE " game";
}

void start(void)
{
    current = twice;
    lives = 1;
    score = 0;
}

void frame(void)
{
    score += current(speed);
}

__attribute__((noinline)) int next_frame(void)
{
    __asm__ volatile("");
    return score < 1000;
}

int main(void)
{
    start();
    while (next_frame()) {
        frame();
#ifdef LOOPS_DIFFERENTLY
        frame();
#endif
    }
    return (int)score;
}
