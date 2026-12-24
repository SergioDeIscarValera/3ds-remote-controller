#ifndef RC3DS_GPU_CTR_H
#define RC3DS_GPU_CTR_H

#include <3ds.h>

#include <stdbool.h>
#include <stddef.h>

/* Waits until the GPU has done all that the queue holds. False when it hangs: it has
   been on one command for longer than any frame takes. */
bool ctr_gpu_finishes(gxCmdQueue_s *queue);

/* Which command of the queue the GPU does not finish. */
void ctr_gpu_tell_where(const gxCmdQueue_s *queue, char *message, size_t capacity);

/* Takes the queue off a GPU that hangs, so that nothing else waits for it. */
void ctr_gpu_give_up(gxCmdQueue_s *queue);

/* citro3d sends the GPU only what changed since the last frame. This makes it send all. */
void ctr_gpu_send_all_again(void);

#endif
