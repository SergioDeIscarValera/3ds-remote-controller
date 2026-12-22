#include "game_memory.h"

#include "game_recording.h"

#include <stdio.h>
#include <string.h>

#define RUN 0x5E5510ED5E5510EDu
#define ISLANDS 0x00180000u
#define HEAP 0x08000000u
#define HEAP_START_OF_MALLOC 0x8000u
#define STACK (HEAP + HEAP_START_OF_MALLOC - STACK_SIZE)
#define STACK_SIZE 64u
#define SMALLEST_ALIGNMENT 0x1000u
#define PT_LOAD 1u
#define PF_W 2u

enum {
    FILE_CAPACITY = 1 << 20,
    IMAGE_CAPACITY = 1 << 18,
    HEAP_CAPACITY = 1 << 20,
    ISLANDS_CAPACITY = 4096,
    REGION_CAPACITY = GAME_MEMORY_RANGES_MOST,
    PATH_CAPACITY = 1024,
    ELF_HEADER_SIZE = 52,
    PROGRAM_HEADER_SIZE = 32,
};

typedef struct {
    uint32_t start;
    uint32_t size;
    uint8_t *bytes;
    bool writable;
} region;

static struct {
    region regions[REGION_CAPACITY];
    size_t region_count;
    uint8_t image[IMAGE_CAPACITY];
    uint32_t image_used;
    uint8_t heap[HEAP_CAPACITY];
    uint32_t heap_used;
    uint8_t islands[ISLANDS_CAPACITY];
    rc3ds_crash *crash;
    uint32_t starts;
    bool started_over;
    bool paused;
} memory;

static uint32_t word_at(const uint8_t *bytes)
{
    return (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8 | (uint32_t)bytes[2] << 16 |
           (uint32_t)bytes[3] << 24;
}

static void add_region(uint32_t start, uint32_t size, uint8_t *bytes, bool writable)
{
    if (memory.region_count < REGION_CAPACITY)
        memory.regions[memory.region_count++] = (region){start, size, bytes, writable};
}

static void load_segment(const uint8_t *file, size_t file_size, const uint8_t *header)
{
    uint32_t offset = word_at(header + 4);
    uint32_t address = word_at(header + 8);
    uint32_t size_in_file = word_at(header + 16);
    uint32_t size = word_at(header + 20);
    if (word_at(header) != PT_LOAD || size > IMAGE_CAPACITY - memory.image_used ||
        size_in_file > size || offset > file_size || size_in_file > file_size - offset)
        return;
    uint8_t *bytes = memory.image + memory.image_used;
    memcpy(bytes, file + offset, size_in_file);
    memory.image_used += size;
    add_region(address, size, bytes, (word_at(header + 24) & PF_W) != 0);
}

static void load_game(const char *directory)
{
    static uint8_t file[FILE_CAPACITY];
    char path[PATH_CAPACITY];
    snprintf(path, sizeof path, "%s/game.elf", directory);
    FILE *source = fopen(path, "rb");
    if (source == NULL)
        return;
    size_t size = fread(file, 1, sizeof file, source);
    fclose(source);
    if (size < ELF_HEADER_SIZE)
        return;
    uint32_t headers = word_at(file + 28);
    uint32_t count = file[44];
    for (uint32_t index = 0; index < count; index++) {
        size_t at = headers + (size_t)index * PROGRAM_HEADER_SIZE;
        if (at + PROGRAM_HEADER_SIZE <= size)
            load_segment(file, size, file + at);
    }
}

static uint8_t *find(uint32_t address, uint32_t size, bool to_write)
{
    for (size_t index = 0; index < memory.region_count; index++) {
        const region *each = &memory.regions[index];
        if (address >= each->start && address - each->start <= each->size &&
            size <= each->size - (address - each->start) && (each->writable || !to_write))
            return each->bytes + (address - each->start);
    }
    return NULL;
}

static const void *reach(void *context, uint32_t address, uint32_t size)
{
    (void)context;
    return find(address, size, false);
}

static bool write_memory(void *context, uint32_t address, rc3ds_span data)
{
    (void)context;
    uint8_t *target = find(address, data.length, true);
    if (target != NULL)
        game_recording_write(target, data.data, data.length);
    return target != NULL;
}

static uint32_t reserve(void *context, uint32_t size)
{
    (void)context;
    uint32_t rounded = (size + SMALLEST_ALIGNMENT - 1) & ~(SMALLEST_ALIGNMENT - 1);
    if (rounded < size || rounded > HEAP_CAPACITY - memory.heap_used)
        return 0;
    uint32_t address = HEAP + memory.heap_used;
    memory.heap_used += rounded;
    return address;
}

static rc3ds_live_result patch(void *context, rc3ds_span copies)
{
    uint32_t count = rc3ds_live_copy_count(copies);
    for (uint32_t index = 0; index < count; index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        if (reach(context, copy.target, copy.size) == NULL ||
            (copy.source != 0 && reach(context, copy.source, copy.size) == NULL))
            return RC3DS_LIVE_UNREACHABLE;
    }
    for (uint32_t index = 0; index < count; index++) {
        rc3ds_memory_copy copy = rc3ds_live_copy_at(copies, index);
        const void *source = copy.source == 0 ? NULL : reach(context, copy.source, copy.size);
        game_recording_write(find(copy.target, copy.size, false), source, copy.size);
    }
    return RC3DS_LIVE_DONE;
}

/* The game is not run, so a test runs the constructors itself. */
static rc3ds_live_result restart(void *context, const rc3ds_live_restart *wanted)
{
    rc3ds_live_result result = patch(context, wanted->copies);
    if (result == RC3DS_LIVE_DONE) {
        rc3ds_crash_forget(memory.crash);
        memory.started_over = true;
        memory.paused = wanted->paused;
    }
    return result;
}

bool game_memory_started_over(bool *paused)
{
    bool started_over = memory.started_over;
    *paused = memory.paused;
    memory.started_over = false;
    memory.starts += started_over ? 1 : 0;
    return started_over;
}

static uint32_t starts(void *context)
{
    (void)context;
    return memory.starts;
}

/* The stack is all zeros until a test writes the return addresses it wants there. */
static rc3ds_live_frame frame(void *context)
{
    (void)context;
    return (rc3ds_live_frame){.stack = STACK, .stack_size = STACK_SIZE};
}

static rc3ds_live_result resume(void *context)
{
    (void)context;
    if (!rc3ds_crash_happened(memory.crash))
        return RC3DS_LIVE_NOT_CRASHED;
    rc3ds_crash_forget(memory.crash);
    return RC3DS_LIVE_DONE;
}

void game_memory_frame(uint32_t frame)
{
    uint32_t count = frame / GAME_MEMORY_FRAMES_A_COUNT;
    for (uint32_t byte = 0; byte < sizeof count; byte++)
        memory.heap[byte] = (uint8_t)(count >> (8 * byte));
}

uint32_t game_memory_ranges(rc3ds_memory_range *ranges)
{
    uint32_t count = 0;
    for (size_t index = 0; index < memory.region_count; index++) {
        const region *each = &memory.regions[index];
        if (each->writable && each->bytes != memory.islands && each->size > 0)
            ranges[count++] = (rc3ds_memory_range){each->bytes, each->size};
    }
    return count;
}

rc3ds_live_port game_memory_open(const char *directory, rc3ds_crash *crash)
{
    memory.crash = crash;
    memory.starts = 1;
    memory.heap_used = HEAP_START_OF_MALLOC;
    load_game(directory);
    add_region(HEAP, sizeof memory.heap, memory.heap, true);
    add_region(ISLANDS, sizeof memory.islands, memory.islands, true);
    return (rc3ds_live_port){
        .run = RUN,
        .islands = ISLANDS,
        .islands_size = sizeof memory.islands,
        .reach = reach,
        .write = write_memory,
        .reserve = reserve,
        .patch = patch,
        .frame = frame,
        .resume = resume,
        .restart = restart,
        .starts = starts,
    };
}
