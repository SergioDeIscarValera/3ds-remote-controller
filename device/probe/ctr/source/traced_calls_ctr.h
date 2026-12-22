#ifndef RC3DS_TRACED_CALLS_CTR_H
#define RC3DS_TRACED_CALLS_CTR_H

#include "rc3ds/trace.h"

/* The calls whose return address on the main thread's stack is the trace's. */
extern rc3ds_trace_calls ctr_traced_calls;

#endif
