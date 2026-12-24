#include "crash_ctr.h"

#include "clock_ctr.h"
#include "frame_start_ctr.h"
#include "gpu_ctr.h"
#include "rc3ds/ctr_memory.h"
#include "recording_ctr.h"
#include "restart_ctr.h"
#include "threads_ctr.h"

#include <3ds.h>

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>

#define HANDLER_STACK_SIZE 0x2000
#define HOLD_MS 30000u
#define HOLD_POLL_NS 5000000LL
#define RESUME_POLL_NS 1000000LL
#define RESUME_POLLS 1000
#define MESSAGE_CAPACITY 256

static rc3ds_crash crash;
static bool (*leave_now)(void);
static atomic_bool resumable;
static atomic_bool resume_wanted;
static u8 handler_stack[HANDLER_STACK_SIZE] __attribute__((aligned(8)));

__attribute__((constructor)) static void prepare_crash(void)
{
    rc3ds_crash_init(&crash);
}

const rc3ds_crash *ctr_crash(void)
{
    return &crash;
}

__attribute__((noreturn)) static void hold_then_leave(void)
{
    ctr_clock_enter_probe();
    u64 deadline = osGetTime() + HOLD_MS;
    atomic_store(&resumable, ctr_on_the_main_thread() && ctr_frame_start_known() &&
                                 !ctr_recording_holds_memory());
    while (leave_now != NULL && !leave_now() && osGetTime() < deadline) {
        bool again = atomic_exchange(&resume_wanted, false);
        bool leave =
            atomic_load(&resumable) && (ctr_restart_wanted() || ctr_recording_asked_to_go());
        if (again || leave) {
            atomic_store(&resumable, false);
            rc3ds_crash_forget(&crash);
            if (again)
                ctr_frame_start_again();
            ctr_recording_go_if_asked();
            ctr_restart_from_here();
        }
        svcSleepThread(HOLD_POLL_NS);
    }
    exit(EXIT_FAILURE);
}

bool ctr_crash_holds_the_game(void)
{
    return rc3ds_crash_happened(&crash) && !atomic_load(&resumable);
}

rc3ds_live_result ctr_crash_resume(void)
{
    if (!rc3ds_crash_happened(&crash))
        return RC3DS_LIVE_NOT_CRASHED;
    if (!atomic_load(&resumable))
        return RC3DS_LIVE_CANNOT_RESUME;
    atomic_store(&resume_wanted, true);
    for (int poll = 0; poll < RESUME_POLLS; poll++) {
        if (!rc3ds_crash_happened(&crash))
            return RC3DS_LIVE_DONE;
        svcSleepThread(RESUME_POLL_NS);
    }
    atomic_store(&resume_wanted, false);
    return RC3DS_LIVE_CANNOT_RESUME;
}

static size_t stack_size_at(u32 sp)
{
    return rc3ds_readable_size((const void *)sp, RC3DS_CRASH_STACK_CAPACITY);
}

static uint8_t kind_of(ERRF_ExceptionType type)
{
    switch (type) {
    case ERRF_EXCEPTION_PREFETCH_ABORT:
        return RC3DS_CRASH_KIND_PREFETCH_ABORT;
    case ERRF_EXCEPTION_DATA_ABORT:
        return RC3DS_CRASH_KIND_DATA_ABORT;
    case ERRF_EXCEPTION_UNDEFINED:
        return RC3DS_CRASH_KIND_UNDEFINED_INSTRUCTION;
    default:
        return RC3DS_CRASH_KIND_VFP;
    }
}

__attribute__((noreturn)) static void on_exception(ERRF_ExceptionInfo *info, CpuRegisters *cpu)
{
    rc3ds_registers registers = {.sp = cpu->sp, .lr = cpu->lr, .pc = cpu->pc, .cpsr = cpu->cpsr};
    for (int index = 0; index < 13; index++)
        registers.r[index] = cpu->r[index];
    rc3ds_crash_record(&crash, kind_of(info->type), info->far, info->fsr, &registers, NULL,
                       (const uint8_t *)cpu->sp, stack_size_at(cpu->sp));
    hold_then_leave();
}

void ctr_crash_watch(bool (*leave)(void))
{
    leave_now = leave;
    threadOnException(on_exception, handler_stack + sizeof handler_stack,
                      WRITE_DATA_TO_HANDLER_STACK);
}

/* Records a crash the game asked for. lr is where the call returns to, and pc the
   call itself, four bytes before in both ARM and Thumb code. No other register
   is known. */
__attribute__((noreturn)) static void report_and_leave(uint8_t kind, const char *message,
                                                       u32 return_address, u32 sp)
{
    rc3ds_registers registers = {.sp = sp, .lr = return_address, .pc = return_address - 4};
    rc3ds_crash_record(&crash, kind, 0, 0, &registers, message, (const uint8_t *)sp,
                       stack_size_at(sp));
    hold_then_leave();
}

__attribute__((noreturn)) void __wrap___assert_func(const char *file, int line,
                                                    const char *function, const char *expression)
{
    char message[MESSAGE_CAPACITY];
    snprintf(message, sizeof message, "assertion \"%s\" failed: file \"%s\", line %d%s%s",
             expression, file, line, function != NULL ? ", function: " : "",
             function != NULL ? function : "");
    fprintf(stderr, "%s\n", message);
    report_and_leave(RC3DS_CRASH_KIND_ASSERTION, message, (u32)__builtin_return_address(0),
                     ctr_stack_pointer());
}

__attribute__((noreturn)) void __wrap_abort(void)
{
    fprintf(stderr, "abort() called\n");
    report_and_leave(RC3DS_CRASH_KIND_ABORT, "abort() called", (u32)__builtin_return_address(0),
                     ctr_stack_pointer());
}

__attribute__((noreturn)) void ctr_crash_gpu_hangs(gxCmdQueue_s *queue, u32 return_address, u32 sp)
{
    char message[MESSAGE_CAPACITY];
    ctr_gpu_tell_where(queue, message, sizeof message);
    fprintf(stderr, "%s\n", message);
    ctr_gpu_recover(queue);
    report_and_leave(RC3DS_CRASH_KIND_GPU_HANG, message, return_address, sp);
}
