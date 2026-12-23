#ifndef RC3DS_CRASH_H
#define RC3DS_CRASH_H

#include "rc3ds/messages.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_CRASH_MESSAGE_CAPACITY 256u
#define RC3DS_CRASH_STACK_CAPACITY 1024u

typedef struct {
    uint32_t r[13];
    uint32_t sp;
    uint32_t lr;
    uint32_t pc;
    uint32_t cpsr;
} rc3ds_registers;

/* The first crash of the game, or the first since the last was forgotten. The
   crashing thread records it once; the host's thread reads it from then on. */
typedef struct {
    atomic_flag claimed;
    atomic_bool recorded;
    rc3ds_crash_report_response report;
    uint8_t message[RC3DS_CRASH_MESSAGE_CAPACITY];
    uint8_t stack[RC3DS_CRASH_STACK_CAPACITY];
} rc3ds_crash;

void rc3ds_crash_init(rc3ds_crash *crash);

/* Returns false when an earlier crash was recorded. message may be NULL; any byte
   that is not printable ASCII becomes '?'. Up to RC3DS_CRASH_STACK_CAPACITY bytes
   of stack are kept. */
bool rc3ds_crash_record(rc3ds_crash *crash, uint8_t kind, uint32_t fault_address, uint32_t status,
                        const rc3ds_registers *registers, const char *message, const uint8_t *stack,
                        size_t stack_size);

/* Makes room for the next crash, once the game goes on after this one. */
void rc3ds_crash_forget(rc3ds_crash *crash);

bool rc3ds_crash_happened(const rc3ds_crash *crash);

/* The crash, or a report of kind none before one. */
rc3ds_crash_report_response rc3ds_crash_report(const rc3ds_crash *crash);

#endif
