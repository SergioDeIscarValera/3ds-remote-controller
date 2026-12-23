/* A game with a piece of libctru and of the probe, to tell their variables apart. */
int score = 3;
static int lives = 2;

extern int session, console_lines, serving, sound_queued, volume;
extern char *fake_heap_end;
void touch_channels(void);

int main(void)
{
    touch_channels();
    return score + lives++ + session + console_lines + serving + sound_queued + volume +
           (fake_heap_end != 0);
}
