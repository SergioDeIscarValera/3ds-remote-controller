#ifndef RC3DS_FRAME_JOB_CTR_H
#define RC3DS_FRAME_JOB_CTR_H

#include <3ds.h>

#include <stdbool.h>

/* Work the probe's thread hands the game's thread, to run where no frame is being
   drawn: between two frames, in the wrapped aptMainLoop. */
void ctr_frame_jobs_init(void);

/* Runs the job on the game's thread and returns true once it is done, or false when the
   game reaches no frame in time, without having run it, or crashed running it. */
bool ctr_frame_job_run(void (*job)(void *context), void *context, s64 timeout_ns);

/* Called by the game's thread from its main loop: runs the job that waits, if any. */
void ctr_frame_jobs_between_frames(void);

#endif
