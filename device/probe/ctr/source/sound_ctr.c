/* Takes the sound back in time. What a game set on ndsp's channels is in variables of
   libctru that go back with its memory, but for the count by which the DSP knows a new
   queue from an old one. The host tells the recorder which they are.

   The DSP has a queue of its own, so each channel drops it and gets again the buffers
   that were waiting then. This file's variables go back with the game too, and so tell
   which they were. A buffer that was half played starts from its beginning.

   A game may queue its sound from a thread of its own, so what it queued changes only while
   no moment is kept. */
#include "sound_ctr.h"

#include "recording_ctr.h"

#include <3ds.h>

#include <stdint.h>
#include <string.h>

#define CHANNELS 24
#define QUEUED_MOST 16u

Result __real_ndspInit(void) __attribute__((weak));
void __real_ndspChnReset(int id) __attribute__((weak));
void __real_ndspChnWaveBufClear(int id) __attribute__((weak));
void __real_ndspChnWaveBufAdd(int id, ndspWaveBuf *buffer) __attribute__((weak));
void ndspiDirtyChn(void) __attribute__((weak));

typedef struct {
    ndspWaveBuf *buffers[QUEUED_MOST];
    uint32_t count;
} sound_queue;

static bool plays;
static sound_queue queues[CHANNELS];

static bool waits(const ndspWaveBuf *buffer)
{
    return buffer->status == NDSP_WBUF_QUEUED || buffer->status == NDSP_WBUF_PLAYING;
}

static void forget_the_ended(sound_queue *queue)
{
    uint32_t left = 0;
    for (uint32_t index = 0; index < queue->count; index++) {
        if (waits(queue->buffers[index]))
            queue->buffers[left++] = queue->buffers[index];
    }
    queue->count = left;
}

Result __wrap_ndspInit(void)
{
    Result started = __real_ndspInit();
    if (R_SUCCEEDED(started))
        plays = true;
    return started;
}

static void forget_all(int id)
{
    ctr_recording_hold_still();
    queues[id].count = 0;
    ctr_recording_let_go_on();
}

void __wrap_ndspChnReset(int id)
{
    __real_ndspChnReset(id);
    forget_all(id);
}

void __wrap_ndspChnWaveBufClear(int id)
{
    __real_ndspChnWaveBufClear(id);
    forget_all(id);
}

/* A buffer that already waits is not added again, by libctru or here. */
void __wrap_ndspChnWaveBufAdd(int id, ndspWaveBuf *buffer)
{
    sound_queue *queue = &queues[id];
    bool waited = waits(buffer);
    __real_ndspChnWaveBufAdd(id, buffer);
    if (waited || !waits(buffer))
        return;
    ctr_recording_hold_still();
    forget_the_ended(queue);
    if (queue->count < QUEUED_MOST)
        queue->buffers[queue->count++] = buffer;
    ctr_recording_let_go_on();
}

void ctr_sound_frame(void)
{
    if (!plays)
        return;
    ctr_recording_hold_still();
    for (int id = 0; id < CHANNELS; id++)
        forget_the_ended(&queues[id]);
    ctr_recording_let_go_on();
}

void ctr_sound_go_back(void)
{
    if (!plays)
        return;
    for (int id = 0; id < CHANNELS; id++) {
        sound_queue then = queues[id];
        __real_ndspChnWaveBufClear(id);
        for (uint32_t index = 0; index < then.count; index++)
            __real_ndspChnWaveBufAdd(id, then.buffers[index]);
    }
    ndspiDirtyChn();
}
