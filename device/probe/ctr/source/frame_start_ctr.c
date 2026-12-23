/* A crash leaves the main thread somewhere below its call to aptMainLoop. That call
   has returned, but its caller is still there, further up the stack, and expects
   only the registers a call preserves: with those and the caller's stack back as
   they were, the call can return again and the loop starts another frame.

   A main loop's frame is a few hundred bytes. One that keeps more on its stack
   goes back without its old contents, which only matters to values the compiler
   had moved within the frame.

   The registers that a call does not preserve hold nothing for the loop, but a debugger
   shows them. They are cleared, so a frame starts the same each time it runs. */
#include "frame_start_ctr.h"

#include <3ds.h>

#include <string.h>

#define KEPT_STACK 0x1000u

typedef struct {
    u32 r4_to_r11[8];
    u32 sp;
    u32 lr;
    double d8_to_d15[8];
    u32 fpscr;
} preserved_registers;

_Static_assert(offsetof(preserved_registers, lr) == 36, "the assembly loads it from there");
_Static_assert(offsetof(preserved_registers, d8_to_d15) == 40, "the assembly stores in this order");
_Static_assert(offsetof(preserved_registers, fpscr) == 104, "the assembly loads it from there");

_Static_assert(sizeof(preserved_registers) == CTR_FRAME_REGISTERS_SIZE, "a moment holds them all");

__attribute__((used)) preserved_registers ctr_frame_start;

extern char *fake_heap_start;
extern u32 __stacksize__;

static struct {
    u32 top;
    u32 size;
    u8 bytes[KEPT_STACK];
} stack;

__attribute__((naked, used)) static void run_the_loop_and_return(void)
{
    __asm__ volatile("bl ctr_main_loop\n"
                     "ldr r1, =ctr_frame_start\n"
                     "ldr lr, [r1, #36]\n"
                     "ldr r2, [r1, #104]\n"
                     "vmsr fpscr, r2\n"
                     "mov r1, #0\n"
                     "mov r2, #0\n"
                     "mov r3, #0\n"
                     "mov r12, #0\n"
                     "vmov d0, r1, r2\n"
                     "vmov d1, r1, r2\n"
                     "vmov d2, r1, r2\n"
                     "vmov d3, r1, r2\n"
                     "vmov d4, r1, r2\n"
                     "vmov d5, r1, r2\n"
                     "vmov d6, r1, r2\n"
                     "vmov d7, r1, r2\n"
                     "cmp r1, r2\n"
                     "bx lr\n"
                     ".ltorg\n");
}

__attribute__((naked)) bool __wrap_aptMainLoop(void)
{
    __asm__ volatile("ldr r0, =ctr_frame_start\n"
                     "stmia r0!, {r4-r11}\n"
                     "str sp, [r0], #4\n"
                     "str lr, [r0], #4\n"
                     "vstmia r0!, {d8-d15}\n"
                     "vmrs r1, fpscr\n"
                     "str r1, [r0]\n"
                     "b run_the_loop_and_return\n"
                     ".ltorg\n");
}

__attribute__((naked, noreturn)) static void restore_and_start(void)
{
    __asm__ volatile("ldr r0, =ctr_frame_start\n"
                     "ldmia r0!, {r4-r11}\n"
                     "ldr sp, [r0], #4\n"
                     "ldr lr, [r0], #4\n"
                     "vldmia r0!, {d8-d15}\n"
                     "ldr r1, [r0]\n"
                     "vmsr fpscr, r1\n"
                     "b run_the_loop_and_return\n"
                     ".ltorg\n");
}

/* libctru gives the main thread the start of the heap for its stack, and starts the
   heap that malloc uses right above it. */
static u32 stack_top(u32 sp)
{
    u32 heap_start = (u32)fake_heap_start;
    return sp <= heap_start && heap_start - sp <= __stacksize__ ? heap_start : sp;
}

void ctr_frame_start_keep_stack(void)
{
    u32 sp = ctr_frame_start.sp;
    if (stack.top == 0)
        stack.top = stack_top(sp);
    u32 size = stack.top - sp;
    stack.size = size <= KEPT_STACK ? size : 0;
    memcpy(stack.bytes, (const void *)sp, stack.size);
}

bool ctr_frame_start_known(void)
{
    return ctr_frame_start.sp != 0;
}

void ctr_frame_start_forget(void)
{
    ctr_frame_start.sp = 0;
}

rc3ds_live_frame ctr_frame_start_place(void)
{
    u32 sp = ctr_frame_start.sp;
    return (rc3ds_live_frame){
        .loop = ctr_frame_start.lr, .stack = sp, .stack_size = stack.top - sp};
}

void ctr_frame_start_again(void)
{
    memcpy((void *)ctr_frame_start.sp, stack.bytes, stack.size);
    restore_and_start();
}

void ctr_frame_start_get_registers(void *registers)
{
    memcpy(registers, &ctr_frame_start, sizeof ctr_frame_start);
}

void ctr_frame_start_set_registers(const void *registers)
{
    memcpy(&ctr_frame_start, registers, sizeof ctr_frame_start);
}

void ctr_frame_start_go(void)
{
    restore_and_start();
}
