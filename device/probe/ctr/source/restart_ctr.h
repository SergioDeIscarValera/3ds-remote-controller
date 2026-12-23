#ifndef RC3DS_RESTART_CTR_H
#define RC3DS_RESTART_CTR_H

#include "rc3ds/live.h"

typedef struct {
    /* Makes the game's memory and the probe ready for main to run again. */
    void (*between_runs)(const rc3ds_live_restart *restart);
    /* What the probe does as the program exits. */
    void (*shut_down)(void);
} ctr_restart_hooks;

void ctr_restart_watch(const ctr_restart_hooks *hooks);

/* Has the game's main loop end, for main to run again once it returns. */
void ctr_restart_ask(const rc3ds_live_restart *restart);
bool ctr_restart_wanted(void);
uint32_t ctr_restart_starts(void);

/* Leaves the main thread's stack as it is and runs main again; on that thread only. */
void ctr_restart_from_here(void) __attribute__((noreturn));

#endif
