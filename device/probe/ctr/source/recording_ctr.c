/* Records the game on the console, and takes it back.

   What a game is, for this: its variables and those of the libraries it draws and
   allocates with, its heap with the main thread's stack at the start, linear memory up to
   the highest address it ever gave out, the code and variables that reloads added, and the
   registers with which its main loop asked for the frame. What the process has open stays
   as it is: the variables of libctru's services and the probe's, which the host lists, and
   the stacks of the other threads. So a moment lasts only while the same threads do.
   sound_ctr.c takes the sound back.

   Going back overwrites the main thread's stack, so it runs on another. The GPU has
   finished what it was given before memory is kept or put back. It has registers of its
   own, which citro3d sends again when a game returns from the HOME Menu; it is told so.

   The frames from the moment to the one the host asked for are replayed without waiting
   for the display. */
#include "recording_ctr.h"

#include "clock_ctr.h"
#include "code_ctr.h"
#include "crash_ctr.h"
#include "frame_job_ctr.h"
#include "frame_start_ctr.h"
#include "input_ctr.h"
#include "live_ctr.h"
#include "metrics_ctr.h"
#include "rc3ds/recorder.h"
#include "room_ctr.h"
#include "sound_ctr.h"
#include "stops_ctr.h"
#include "threads_ctr.h"

#include <3ds.h>

#include <c3d/renderqueue.h>
#include <malloc.h>
#include <reent.h>
#include <stdatomic.h>
#include <string.h>
#include <unistd.h>

#define UNLOCKED 1
#define SMALLEST_ROOM 0x40000u
#define ADDED_MOST 8u
#define STACK_SIZE 0x2000u
#define JOB_TIMEOUT_NS 2000000000LL
#define GO_POLL_NS 500000LL
#define GO_POLLS 4000
#define TICKS_PER_FRAME (SYSCLOCK_ARM11 / 60)
#define GAMES_SHARE 50u
#define LONGEST_REST 600u
#define DEFAULT_MAIN_PRIORITY 0x30
#define HIGHEST_APPLICATION_PRIORITY 0x18

extern u32 __ctru_heap;
extern u32 __ctru_linear_heap;
extern u8 __bss_start__[];
extern u8 __end__[];

void *__real_linearAlloc(size_t size);
void *__real_linearMemAlign(size_t size, size_t alignment);
bool __real_C3D_Init(size_t command_buffer_size) __attribute__((weak));
bool __real_C3D_FrameBegin(u8 flags) __attribute__((weak));
void __real_C3D_FrameSync(void) __attribute__((weak));
void __real_aptHook(aptHookCookie *cookie, aptHookFn callback, void *param);

typedef struct {
    uint8_t registers[CTR_FRAME_REGISTERS_SIZE];
    rc3ds_input_keys keys;
} machine;

_Static_assert(sizeof(machine) <= RC3DS_RECORDER_MACHINE_SIZE, "a moment holds the machine");

/* The guard is for what was recorded, which the main thread adds to and the probe's own
   thread changes with the game's memory. */
static struct {
    LightLock guard;
    volatile bool holds_memory;
    rc3ds_pacer *pacer;
    rc3ds_recorder *recorder;
    uint8_t *room;
    uint32_t room_size;
    rc3ds_memory_range *except;
    uint32_t fixed_exceptions;
    uint32_t frame;
    uint32_t ended;
    const rc3ds_moment *destination;
    uint32_t to_run;
    uint32_t hurry_until;
    bool replays;
    s32 priority;
    atomic_bool go;
    rc3ds_memory_range added[ADDED_MOST];
    uint32_t added_count;
    uint8_t *linear_end;
    bool starting_citro3d;
    aptHookFn citro3d;
} recording = {.guard = UNLOCKED};

static u8 going_stack[STACK_SIZE] __attribute__((aligned(8), used));

void *__wrap_linearMemAlign(size_t size, size_t alignment)
{
    uint8_t *given = __real_linearMemAlign(size, alignment);
    if (given != NULL && given + size > recording.linear_end)
        recording.linear_end = given + size;
    return given;
}

void *__wrap_linearAlloc(size_t size)
{
    uint8_t *given = __real_linearAlloc(size);
    if (given != NULL && given + size > recording.linear_end)
        recording.linear_end = given + size;
    return given;
}

/* citro3d hooks what it does when the game comes back from the HOME Menu as it starts. */
bool __wrap_C3D_Init(size_t command_buffer_size)
{
    recording.starting_citro3d = true;
    bool started = __real_C3D_Init(command_buffer_size);
    recording.starting_citro3d = false;
    return started;
}

void __wrap_aptHook(aptHookCookie *cookie, aptHookFn callback, void *param)
{
    if (recording.starting_citro3d)
        recording.citro3d = callback;
    __real_aptHook(cookie, callback, param);
}

static bool hurries(void)
{
    return recording.replays &&
           (recording.frame < recording.hurry_until || rc3ds_pacer_hurries(recording.pacer));
}

bool ctr_recording_hurries(void)
{
    return hurries() && ctr_on_the_main_thread();
}

bool __wrap_C3D_FrameBegin(u8 flags)
{
    if (ctr_recording_hurries())
        return __real_C3D_FrameBegin(flags & ~C3D_FRAME_SYNCDRAW);
    bool begun = __real_C3D_FrameBegin(flags);
    if ((flags & C3D_FRAME_SYNCDRAW) != 0)
        ctr_metrics_citro3d_waited();
    return begun;
}

void __wrap_C3D_FrameSync(void)
{
    if (ctr_recording_hurries())
        return;
    __real_C3D_FrameSync();
    ctr_metrics_citro3d_waited();
}

typedef struct {
    rc3ds_memory_range ranges[RC3DS_HISTORY_RANGES];
    uint32_t count;
} memory_list;

/* Adds what the game can read and write between two addresses. The rest was lent to the
   system. */
static void add_memory(memory_list *list, u32 start, u32 end)
{
    MemInfo memory;
    PageInfo page;
    for (u32 at = start; at < end && list->count < RC3DS_HISTORY_RANGES;) {
        if (R_FAILED(svcQueryMemory(&memory, &page, at)) || memory.size == 0)
            return;
        u32 stop = memory.base_addr + memory.size;
        if (stop > end)
            stop = end;
        if ((memory.perm & MEMPERM_READ) != 0 && (memory.perm & MEMPERM_WRITE) != 0)
            list->ranges[list->count++] = (rc3ds_memory_range){(uint8_t *)at, stop - at};
        at = stop;
    }
}

static void add_variables(memory_list *list)
{
    MemInfo memory;
    PageInfo page;
    if (R_SUCCEEDED(svcQueryMemory(&memory, &page, (u32)__bss_start__)))
        add_memory(list, memory.base_addr, (u32)__end__);
}

static memory_list game_memory(void)
{
    memory_list list = {.count = 0};
    add_variables(&list);
    add_memory(&list, __ctru_heap, (u32)sbrk(0));
    for (uint32_t index = 0; index < recording.added_count; index++) {
        const rc3ds_memory_range *added = &recording.added[index];
        add_memory(&list, (u32)added->start, (u32)added->start + added->size);
    }
    add_memory(&list, __ctru_linear_heap, (u32)recording.linear_end);
    return list;
}

/* The host's list of variables, then the stacks, which all lie further up. */
static rc3ds_memory_map exceptions(void)
{
    uint32_t stacks = ctr_threads_memory(recording.except + recording.fixed_exceptions);
    return (rc3ds_memory_map){recording.except, recording.fixed_exceptions + stacks};
}

void ctr_recording_hold_still(void)
{
    LightLock_Lock(&recording.guard);
}

void ctr_recording_let_go_on(void)
{
    LightLock_Unlock(&recording.guard);
}

/* Memory is kept with the allocator locked, and put back like that, whatever a crash left
   of the lock. At the highest priority no other thread of the core gets to run, and so
   none waits for that lock, which would be lost on it when the lock goes back. */
static void hold_memory_still(void)
{
    ctr_metrics_wait_for_the_gpu();
    if (R_FAILED(svcGetThreadPriority(&recording.priority, CUR_THREAD_HANDLE)))
        recording.priority = DEFAULT_MAIN_PRIORITY;
    svcSetThreadPriority(CUR_THREAD_HANDLE, HIGHEST_APPLICATION_PRIORITY);
    LightLock_Lock(&recording.guard);
    __malloc_lock(_REENT);
    recording.holds_memory = true;
}

static void let_memory_go_on(void)
{
    recording.holds_memory = false;
    svcSetThreadPriority(CUR_THREAD_HANDLE, recording.priority);
    __malloc_unlock(_REENT);
    LightLock_Unlock(&recording.guard);
}

bool ctr_recording_holds_memory(void)
{
    return recording.holds_memory;
}

/* Keeping a moment stops the game for as long as it takes to read all its memory. Many
   frames then go by before the next, so that the game keeps nearly all of its time. */
static void rest_after(u64 ticks)
{
    u64 frames = ticks * GAMES_SHARE / TICKS_PER_FRAME;
    rc3ds_recorder_rest(recording.recorder,
                        frames < LONGEST_REST ? (uint32_t)frames : LONGEST_REST);
    ctr_metrics_held();
}

static bool keep(void)
{
    u64 began = ctr_clock_now();
    machine now = {.keys = ctr_input()->keys};
    ctr_frame_start_get_registers(now.registers);
    hold_memory_still();
    ctr_code_flush_caches();
    memory_list memory = game_memory();
    bool kept =
        rc3ds_recorder_keep(recording.recorder, (rc3ds_memory_map){memory.ranges, memory.count},
                            exceptions(), &now, sizeof now);
    let_memory_go_on();
    rest_after(ctr_clock_now() - began);
    return kept;
}

/* Shows again the frames that were on the screens. A buffer is presented as its number
   changes, and it has to end up the same. */
static void present_screens(void)
{
    if (!gspHasGpuRight() || gfxGetFramebuffer(GFX_TOP, GFX_LEFT, NULL, NULL) == NULL)
        return;
    for (int time = 0; time < 2; time++) {
        gfxScreenSwapBuffers(GFX_TOP, gfxIs3D());
        gfxScreenSwapBuffers(GFX_BOTTOM, false);
    }
}

__attribute__((noreturn, used)) static void go(void)
{
    const rc3ds_moment *moment = recording.destination;
    const machine *then = rc3ds_recorder_machine(moment);
    hold_memory_still();
    rc3ds_recorder_go_back(recording.recorder, moment, exceptions());
    ctr_frame_start_set_registers(then->registers);
    ctr_input()->keys = then->keys;
    rc3ds_pacer_place(recording.pacer, moment->frame, recording.to_run);
    ctr_sound_go_back();
    ctr_code_flush_caches();
    let_memory_go_on();
    if (recording.citro3d != NULL)
        recording.citro3d(APTHOOK_ONRESTORE, NULL);
    present_screens();
    recording.ended = RC3DS_RECORDER_NOWHERE;
    ctr_metrics_held();
    atomic_store(&recording.go, false);
    ctr_frame_start_go();
}

__attribute__((naked, noreturn)) static void go_on_another_stack(void)
{
    __asm__ volatile("ldr sp, =going_stack + %c0\n"
                     "b go\n"
                     ".ltorg\n" ::"i"(STACK_SIZE));
}

bool ctr_recording_asked_to_go(void)
{
    return atomic_load(&recording.go);
}

void ctr_recording_go_if_asked(void)
{
    if (ctr_recording_asked_to_go())
        go_on_another_stack();
}

static rc3ds_recorder_mode mode(void)
{
    return recording.recorder == NULL ? RC3DS_RECORDER_OFF
                                      : rc3ds_recorder_status_now(recording.recorder).mode;
}

static bool records(void)
{
    return mode() != RC3DS_RECORDER_OFF;
}

void ctr_recording_frame(uint32_t frame)
{
    recording.frame = frame;
    recording.ended = recording.recorder == NULL ? RC3DS_RECORDER_NOWHERE
                                                 : rc3ds_recorder_records(recording.recorder);
    recording.replays = false;
    if (!records())
        return;
    if (ctr_threads_changed())
        ctr_recording_start_again();
    ctr_sound_frame();
    LightLock_Lock(&recording.guard);
    rc3ds_recorder_order order = rc3ds_recorder_frame(recording.recorder, frame);
    LightLock_Unlock(&recording.guard);
    recording.replays = mode() == RC3DS_RECORDER_REPLAYS;
    if (hurries()) /* its time is no measure of the game */
        ctr_metrics_held();
    switch (order) {
    case RC3DS_RECORDER_GO_ON:
        return;
    case RC3DS_RECORDER_KEEP:
        keep();
        return;
    case RC3DS_RECORDER_GO_BACK:
        recording.destination = rc3ds_recorder_loop_start(recording.recorder);
        recording.to_run = RC3DS_PACER_FREE;
        if (recording.destination != NULL)
            go_on_another_stack();
        return;
    }
}

uint32_t ctr_recording_ended(void)
{
    return recording.ended;
}

void ctr_recording_start_again(void)
{
    LightLock_Lock(&recording.guard);
    if (records())
        rc3ds_recorder_start_again(recording.recorder);
    LightLock_Unlock(&recording.guard);
}

/* In the order of the addresses, which go down as the probe takes more: each lies right
   below the one before, unless the probe took some for itself in between. */
static void add_below(uint8_t *start, uint32_t size)
{
    rc3ds_memory_range *lowest = &recording.added[0];
    if (recording.added_count > 0 && start + size == lowest->start) {
        *lowest = (rc3ds_memory_range){start, size + lowest->size};
        return;
    }
    if (recording.added_count == ADDED_MOST)
        return;
    memmove(recording.added + 1, recording.added,
            recording.added_count * sizeof recording.added[0]);
    recording.added[0] = (rc3ds_memory_range){start, size};
    recording.added_count++;
}

void ctr_recording_add_memory(void *start, uint32_t size)
{
    LightLock_Lock(&recording.guard);
    add_below(start, size);
    LightLock_Unlock(&recording.guard);
}

void ctr_recording_write(uint32_t address, const void *source, uint32_t size)
{
    LightLock_Lock(&recording.guard);
    if (source == NULL)
        memset((void *)address, 0, size);
    else
        memcpy((void *)address, source, size);
    if (records())
        rc3ds_history_rewrite(&recording.recorder->history, (const uint8_t *)address, source, size);
    LightLock_Unlock(&recording.guard);
}

uint64_t ctr_recording_tick(uint64_t now)
{
    if (!records())
        return now;
    LightLock_Lock(&recording.guard);
    uint64_t told = rc3ds_recorder_tick(recording.recorder, now);
    LightLock_Unlock(&recording.guard);
    return told;
}

static void scan(rc3ds_input *input, const rc3ds_pad *real)
{
    rc3ds_pad pad;
    if (rc3ds_recorder_replays_pad(recording.recorder, &pad)) {
        rc3ds_input_scan_again(input, &pad);
        return;
    }
    rc3ds_input_scan(input, real);
    rc3ds_recorder_pad(recording.recorder, rc3ds_input_pad(input));
}

void ctr_recording_scan(rc3ds_input *input, const rc3ds_pad *real)
{
    if (!records() || !ctr_on_the_main_thread()) {
        rc3ds_input_scan(input, real);
        return;
    }
    LightLock_Lock(&recording.guard);
    scan(input, real);
    LightLock_Unlock(&recording.guard);
}

/* A recording leaves the game as much of the heap as it takes. */
static bool take_room(uint32_t wanted)
{
    if (recording.room != NULL)
        return true;
    uint32_t most = ctr_room_left() / 2;
    uint32_t size = wanted < most ? wanted : most;
    if (size < SMALLEST_ROOM)
        return false;
    recording.room = ctr_room_take(size);
    recording.room_size = size;
    return recording.room != NULL;
}

/* The recorder comes first in the room, then the exceptions, and the recording after. */
static void settle_in(const rc3ds_recording_order *order)
{
    uint32_t recorder_size = (sizeof(rc3ds_recorder) + 7u) & ~7u;
    recording.except = (rc3ds_memory_range *)(void *)(recording.room + recorder_size);
    recording.fixed_exceptions = order->except_count;
    for (uint32_t index = 0; index < order->except_count; index++) {
        rc3ds_address_range range = rc3ds_live_range_at(order->except, index);
        recording.except[index] = (rc3ds_memory_range){(uint8_t *)range.address, range.size};
    }
    uint8_t *rest = (uint8_t *)(recording.except + order->except_count + CTR_THREADS_MOST);
    rc3ds_recorder *recorder = (rc3ds_recorder *)(void *)recording.room;
    rc3ds_recorder_start(recorder, rest, recording.room_size - (uint32_t)(rest - recording.room),
                         order->interval);
    recording.recorder = recorder;
}

typedef struct {
    const rc3ds_recording_order *order;
    const rc3ds_replay *replay;
    rc3ds_recording_result result;
} recording_job;

static void start_in_frame(void *context)
{
    recording_job *job = context;
    uint32_t books =
        (job->order->except_count + CTR_THREADS_MOST) * (uint32_t)sizeof(rc3ds_memory_range);
    job->result = RC3DS_RECORDING_NO_ROOM;
    if (!take_room(job->order->room) || books > SMALLEST_ROOM / 4)
        return;
    ctr_threads_changed();
    settle_in(job->order);
    rc3ds_recorder_frame(recording.recorder, recording.frame);
    if (keep())
        job->result = RC3DS_RECORDING_DONE;
    else
        rc3ds_recorder_stop(recording.recorder);
}

static void stop_in_frame(void *context)
{
    recording_job *job = context;
    if (recording.recorder != NULL)
        rc3ds_recorder_stop(recording.recorder);
    job->result = RC3DS_RECORDING_DONE;
}

static void keep_in_frame(void *context)
{
    recording_job *job = context;
    if (records() && ctr_threads_changed())
        ctr_recording_start_again();
    else if (records())
        job->result = keep() ? RC3DS_RECORDING_DONE : RC3DS_RECORDING_NO_ROOM;
}

static void aim(void *context)
{
    recording_job *job = context;
    job->result = RC3DS_RECORDING_NOT_THERE;
    if (records() && ctr_threads_changed())
        ctr_recording_start_again();
    if (!records())
        return;
    recording.destination = rc3ds_recorder_aim(recording.recorder, job->replay);
    if (recording.destination == NULL)
        return;
    recording.to_run = job->replay->until == RC3DS_RECORDER_NOWHERE
                           ? job->replay->frame - recording.destination->frame
                           : RC3DS_PACER_FREE;
    recording.hurry_until = job->replay->frame;
    atomic_store(&recording.go, true);
    job->result = RC3DS_RECORDING_DONE;
}

/* Runs a job between two frames, or right here when the main thread is parked. */
static rc3ds_recording_result run(void (*work)(void *context), recording_job *job)
{
    if (ctr_crash_holds_the_game())
        return RC3DS_RECORDING_CANNOT_LEAVE;
    if (ctr_main_thread_is_parked())
        work(job);
    else if (!ctr_frame_job_run(work, job, JOB_TIMEOUT_NS))
        return RC3DS_RECORDING_NO_FRAME;
    return job->result;
}

static rc3ds_recording_result start(void *context, const rc3ds_recording_order *order,
                                    uint32_t *room)
{
    (void)context;
    if (ctr_main_thread_is_parked())
        return RC3DS_RECORDING_NO_FRAME;
    recording_job job = {.order = order};
    rc3ds_recording_result result = run(start_in_frame, &job);
    *room = recording.room_size;
    return result;
}

static rc3ds_recording_result stop(void *context)
{
    (void)context;
    recording_job job = {.result = RC3DS_RECORDING_DONE};
    return run(stop_in_frame, &job);
}

static rc3ds_recording_result keep_this(void *context)
{
    (void)context;
    if (ctr_main_thread_is_parked())
        return RC3DS_RECORDING_NO_FRAME;
    recording_job job = {.result = RC3DS_RECORDING_NOT_THERE};
    return run(keep_in_frame, &job);
}

/* Waits for the game to be there, so what the host asks next finds it so. */
static rc3ds_recording_result go_to(void *context, const rc3ds_replay *wanted, uint32_t *moment)
{
    (void)context;
    recording_job job = {.replay = wanted};
    rc3ds_recording_result result = run(aim, &job);
    if (result != RC3DS_RECORDING_DONE)
        return result;
    *moment = recording.destination->frame;
    for (int poll = 0; poll < GO_POLLS && ctr_recording_asked_to_go(); poll++)
        svcSleepThread(GO_POLL_NS);
    return ctr_recording_asked_to_go() ? RC3DS_RECORDING_NO_FRAME : RC3DS_RECORDING_DONE;
}

static rc3ds_recording_status_response status(void *context)
{
    (void)context;
    rc3ds_recording_status_response response = {.first = RC3DS_RECORDER_NOWHERE,
                                                .strayed = RC3DS_RECORDER_NOWHERE,
                                                .changed = RC3DS_RECORDER_NOWHERE};
    if (recording.recorder == NULL)
        return response;
    rc3ds_recorder_status now = rc3ds_recorder_status_now(recording.recorder);
    return (rc3ds_recording_status_response){
        .mode = (uint8_t)now.mode,
        .first = now.first,
        .last = now.last,
        .strayed = now.strayed,
        .changed = now.changed,
        .loops = now.loops,
        .moments = now.moments,
        .used = now.used,
        .room = recording.room_size,
    };
}

static void take_over(void *context)
{
    (void)context;
    if (recording.recorder != NULL)
        rc3ds_recorder_take_over(recording.recorder);
}

rc3ds_recording_port ctr_recording_port(rc3ds_pacer *pacer)
{
    recording.pacer = pacer;
    return (rc3ds_recording_port){
        .start = start,
        .stop = stop,
        .keep = keep_this,
        .go = go_to,
        .status = status,
        .take_over = take_over,
    };
}
