#include "rc3ds/crash.h"

#include <string.h>

#define FIRST_PRINTABLE 0x20u
#define LAST_PRINTABLE 0x7Eu

void rc3ds_crash_init(rc3ds_crash *crash)
{
    atomic_flag_clear(&crash->claimed);
    atomic_init(&crash->recorded, false);
    memset(&crash->report, 0, sizeof crash->report);
}

static uint32_t copy_printable(uint8_t *out, const char *message)
{
    uint32_t length = 0;
    if (message == NULL)
        return 0;
    for (; length < RC3DS_CRASH_MESSAGE_CAPACITY && message[length] != '\0'; length++) {
        uint8_t byte = (uint8_t)message[length];
        bool printable = byte >= FIRST_PRINTABLE && byte <= LAST_PRINTABLE;
        out[length] = printable || byte == '\n' ? byte : (uint8_t)'?';
    }
    return length;
}

bool rc3ds_crash_record(rc3ds_crash *crash, uint8_t kind, uint32_t fault_address, uint32_t status,
                        const rc3ds_registers *registers, const char *message, const uint8_t *stack,
                        size_t stack_size)
{
    if (atomic_flag_test_and_set(&crash->claimed))
        return false;
    if (stack_size > RC3DS_CRASH_STACK_CAPACITY)
        stack_size = RC3DS_CRASH_STACK_CAPACITY;
    if (stack_size > 0)
        memcpy(crash->stack, stack, stack_size);
    rc3ds_crash_report_response *report = &crash->report;
    *report = (rc3ds_crash_report_response){
        .kind = kind,
        .fault_address = fault_address,
        .status = status,
        .r0 = registers->r[0],
        .r1 = registers->r[1],
        .r2 = registers->r[2],
        .r3 = registers->r[3],
        .r4 = registers->r[4],
        .r5 = registers->r[5],
        .r6 = registers->r[6],
        .r7 = registers->r[7],
        .r8 = registers->r[8],
        .r9 = registers->r[9],
        .r10 = registers->r[10],
        .r11 = registers->r[11],
        .r12 = registers->r[12],
        .sp = registers->sp,
        .lr = registers->lr,
        .pc = registers->pc,
        .cpsr = registers->cpsr,
        .message = {crash->message, copy_printable(crash->message, message)},
        .stack = {crash->stack, (uint32_t)stack_size},
    };
    atomic_store(&crash->recorded, true);
    return true;
}

void rc3ds_crash_forget(rc3ds_crash *crash)
{
    atomic_store(&crash->recorded, false);
    atomic_flag_clear(&crash->claimed);
}

bool rc3ds_crash_happened(const rc3ds_crash *crash)
{
    return atomic_load(&crash->recorded);
}

rc3ds_crash_report_response rc3ds_crash_report(const rc3ds_crash *crash)
{
    if (!rc3ds_crash_happened(crash))
        return (rc3ds_crash_report_response){.kind = RC3DS_CRASH_KIND_NONE};
    return crash->report;
}
