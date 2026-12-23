typedef struct {
    unsigned flags;
    unsigned short syncCount, position;
    void *buffer;
} channel;

static channel ndspChn[24];

void touch_channels(void)
{
    ndspChn[3].syncCount++;
}
