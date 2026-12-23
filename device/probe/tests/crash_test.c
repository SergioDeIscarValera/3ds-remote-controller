#include "check.h"
#include "rc3ds/crash.h"

#include <string.h>

static rc3ds_registers numbered_registers(void)
{
    rc3ds_registers registers = {
        .sp = 0x0FFFFF00, .lr = 0x00100100, .pc = 0x00100200, .cpsr = 0x10};
    for (uint32_t index = 0; index < 13; index++)
        registers.r[index] = 0x100 + index;
    return registers;
}

static void nothing_is_reported_before_a_crash(void)
{
    static rc3ds_crash crash;
    rc3ds_crash_init(&crash);

    rc3ds_crash_report_response report = rc3ds_crash_report(&crash);

    CHECK(!rc3ds_crash_happened(&crash));
    CHECK(report.kind == RC3DS_CRASH_KIND_NONE && report.pc == 0);
    CHECK(report.message.length == 0 && report.stack.length == 0);
}

static void a_crash_keeps_its_registers_and_stack(void)
{
    static rc3ds_crash crash;
    const uint8_t stack[] = {1, 2, 3, 4, 5, 6, 7, 8};
    rc3ds_registers registers = numbered_registers();
    rc3ds_crash_init(&crash);

    CHECK(rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_DATA_ABORT, 0, 0x805, &registers, NULL, stack,
                             sizeof stack));

    rc3ds_crash_report_response report = rc3ds_crash_report(&crash);
    CHECK(rc3ds_crash_happened(&crash));
    CHECK(report.kind == RC3DS_CRASH_KIND_DATA_ABORT && report.status == 0x805);
    CHECK(report.r0 == 0x100 && report.r7 == 0x107 && report.r12 == 0x10C);
    CHECK(report.sp == 0x0FFFFF00 && report.lr == 0x00100100 && report.pc == 0x00100200);
    CHECK(report.cpsr == 0x10 && report.message.length == 0);
    CHECK(report.stack.length == sizeof stack &&
          memcmp(report.stack.data, stack, sizeof stack) == 0);
}

static void only_the_first_crash_is_kept(void)
{
    static rc3ds_crash crash;
    rc3ds_registers registers = numbered_registers();
    rc3ds_crash_init(&crash);
    rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_UNDEFINED_INSTRUCTION, 0, 0, &registers, "first",
                       NULL, 0);

    registers.pc = 0xDEAD;
    CHECK(!rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_ABORT, 0, 0, &registers, "second", NULL, 0));

    rc3ds_crash_report_response report = rc3ds_crash_report(&crash);
    CHECK(report.kind == RC3DS_CRASH_KIND_UNDEFINED_INSTRUCTION && report.pc == 0x00100200);
    CHECK(report.message.length == 5 && memcmp(report.message.data, "first", 5) == 0);
}

static void a_forgotten_crash_makes_room_for_the_next(void)
{
    static rc3ds_crash crash;
    rc3ds_registers registers = numbered_registers();
    rc3ds_crash_init(&crash);
    rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_ASSERTION, 0, 0, &registers, "first", NULL, 0);

    rc3ds_crash_forget(&crash);

    CHECK(!rc3ds_crash_happened(&crash));
    CHECK(rc3ds_crash_report(&crash).kind == RC3DS_CRASH_KIND_NONE);
    CHECK(rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_ABORT, 0, 0, &registers, "second", NULL, 0));
    CHECK(rc3ds_crash_report(&crash).kind == RC3DS_CRASH_KIND_ABORT);
}

static void the_message_is_kept_printable_and_short(void)
{
    static rc3ds_crash crash;
    static char long_message[RC3DS_CRASH_MESSAGE_CAPACITY + 50];
    rc3ds_registers registers = numbered_registers();
    rc3ds_crash_init(&crash);
    rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_ASSERTION, 0, 0, &registers, "x\x01y\n\xc3\xbc",
                       NULL, 0);

    rc3ds_crash_report_response report = rc3ds_crash_report(&crash);
    CHECK(report.message.length == 6 && memcmp(report.message.data, "x?y\n??", 6) == 0);

    rc3ds_crash_init(&crash);
    memset(long_message, 'a', sizeof long_message - 1);
    rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_ASSERTION, 0, 0, &registers, long_message, NULL, 0);
    CHECK(rc3ds_crash_report(&crash).message.length == RC3DS_CRASH_MESSAGE_CAPACITY);
}

static void the_stack_is_cut_at_its_capacity(void)
{
    static rc3ds_crash crash;
    static uint8_t stack[RC3DS_CRASH_STACK_CAPACITY + 64];
    rc3ds_registers registers = numbered_registers();
    rc3ds_crash_init(&crash);

    rc3ds_crash_record(&crash, RC3DS_CRASH_KIND_PREFETCH_ABORT, 0xDEAD0000, 0, &registers, NULL,
                       stack, sizeof stack);

    CHECK(rc3ds_crash_report(&crash).stack.length == RC3DS_CRASH_STACK_CAPACITY);
}

int main(void)
{
    RUN(nothing_is_reported_before_a_crash);
    RUN(a_crash_keeps_its_registers_and_stack);
    RUN(only_the_first_crash_is_kept);
    RUN(a_forgotten_crash_makes_room_for_the_next);
    RUN(the_message_is_kept_printable_and_short);
    RUN(the_stack_is_cut_at_its_capacity);
    return check_failures == 0 ? 0 : 1;
}
