#include "rc3ds/state.h"

#include <stdint.h>
#include <string.h>

#define NONE 0u
#define READ_ATTEMPTS 8u
#define REPLACEMENT '?'

static bool is_name_character(char character)
{
    return (character >= 'a' && character <= 'z') || (character >= 'A' && character <= 'Z') ||
           (character >= '0' && character <= '9') || character == '_' || character == '.' ||
           character == '-';
}

static bool is_name(const char *name)
{
    size_t length = 0;
    if (name == NULL)
        return false;
    for (; name[length] != '\0'; length++)
        if (length == RC3DS_STATE_NAME_MAX || !is_name_character(name[length]))
            return false;
    return length > 0;
}

static bool is_known_kind(uint8_t kind)
{
    return kind <= RC3DS_STATE_KIND_TEXT;
}

static rc3ds_state_watch *find(rc3ds_state *state, const char *name)
{
    for (uint32_t index = 0; index < state->count; index++)
        if (strcmp(state->watches[index].name, name) == 0)
            return &state->watches[index];
    return NULL;
}

rc3ds_state_result rc3ds_state_watch_value(rc3ds_state *state, const char *name, uint8_t kind,
                                           const void *source, size_t text_capacity)
{
    if (!is_name(name) || !is_known_kind(kind) || source == NULL)
        return RC3DS_STATE_INVALID;
    rc3ds_state_watch *watch = find(state, name);
    if (watch == NULL) {
        if (state->count == RC3DS_STATE_VALUES)
            return RC3DS_STATE_FULL;
        watch = &state->watches[state->count++];
        strcpy(watch->name, name);
    }
    watch->kind = kind;
    watch->source = source;
    watch->text_capacity = text_capacity;
    return RC3DS_STATE_WATCHED;
}

#define MALFORMED 0u
#define CUT_SHORT SIZE_MAX

/* Bytes of the UTF-8 sequence starting at text: MALFORMED for overlong forms,
   surrogates and code points past U+10FFFF, as the host's decoder holds them,
   and CUT_SHORT when the bytes end inside a sequence that was valid so far. */
static size_t sequence_length(const uint8_t *text, size_t available)
{
    uint8_t lead = text[0];
    size_t length;
    uint8_t low = 0x80;
    uint8_t high = 0xBF;

    if (lead < 0x80)
        return 1;
    if (lead >= 0xC2 && lead <= 0xDF)
        length = 2;
    else if (lead >= 0xE0 && lead <= 0xEF)
        length = 3;
    else if (lead >= 0xF0 && lead <= 0xF4)
        length = 4;
    else
        return MALFORMED;
    if (lead == 0xE0)
        low = 0xA0;
    else if (lead == 0xED)
        high = 0x9F;
    else if (lead == 0xF0)
        low = 0x90;
    else if (lead == 0xF4)
        high = 0x8F;
    for (size_t index = 1; index < length; index++) {
        if (index == available)
            return CUT_SHORT;
        if (text[index] < low || text[index] > high)
            return MALFORMED;
        low = 0x80;
        high = 0xBF;
    }
    return length;
}

/* Copies text up to its NUL or the limit as valid UTF-8: a malformed byte reads
   as '?', and a character the limit cuts short is left out. */
static uint8_t copy_text(const char *source, size_t capacity, uint8_t *out)
{
    const uint8_t *text = (const uint8_t *)source;
    size_t limit = capacity < RC3DS_STATE_TEXT_MAX ? capacity : RC3DS_STATE_TEXT_MAX;
    size_t available = 0;
    size_t used = 0;

    while (available < limit && text[available] != 0)
        available++;
    while (used < available) {
        size_t length = sequence_length(text + used, available - used);
        if (length == CUT_SHORT && available == limit)
            break;
        if (length == MALFORMED || length == CUT_SHORT) {
            out[used++] = REPLACEMENT;
            continue;
        }
        memcpy(out + used, text + used, length);
        used += length;
    }
    return (uint8_t)used;
}

static uint32_t number_of(const rc3ds_state_watch *watch)
{
    uint32_t number = 0;
    switch (watch->kind) {
    case RC3DS_STATE_KIND_BOOL:
        return *(const bool *)watch->source ? 1u : 0u;
    case RC3DS_STATE_KIND_I32:
    case RC3DS_STATE_KIND_U32:
    case RC3DS_STATE_KIND_F32:
        memcpy(&number, watch->source, sizeof number);
        return number;
    default:
        return 0;
    }
}

static unsigned free_copy(unsigned published, unsigned reading)
{
    for (unsigned copy = 1; copy <= RC3DS_STATE_COPIES; copy++)
        if (copy != published && copy != reading)
            return copy;
    return NONE;
}

void rc3ds_state_frame(rc3ds_state *state)
{
    unsigned published = atomic_load(&state->published);
    unsigned reading = atomic_load(&state->reading);
    unsigned chosen = free_copy(published, reading);
    rc3ds_state_copy *copy = &state->copies[chosen - 1];

    copy->frame = state->frames++;
    copy->count = state->count;
    for (uint32_t index = 0; index < state->count; index++) {
        const rc3ds_state_watch *watch = &state->watches[index];
        copy->kinds[index] = watch->kind;
        copy->numbers[index] = number_of(watch);
        copy->text_lengths[index] =
            watch->kind == RC3DS_STATE_KIND_TEXT
                ? copy_text(watch->source, watch->text_capacity, copy->texts[index])
                : 0;
    }
    atomic_store(&state->published, chosen);
}

/* The names stay until other ones take their place, for the thread that reads the
   last copy. */
void rc3ds_state_forget(rc3ds_state *state)
{
    state->count = 0;
    state->frames = 0;
    atomic_store(&state->published, NONE);
}

bool rc3ds_state_read(rc3ds_state *state, rc3ds_state_copy *out)
{
    for (unsigned attempt = 0; attempt < READ_ATTEMPTS; attempt++) {
        unsigned published = atomic_load(&state->published);
        if (published == NONE) {
            *out = (rc3ds_state_copy){0};
            return true;
        }
        atomic_store(&state->reading, published);
        if (atomic_load(&state->published) == published) {
            *out = state->copies[published - 1];
            atomic_store(&state->reading, NONE);
            return true;
        }
    }
    atomic_store(&state->reading, NONE);
    return false;
}

const char *rc3ds_state_name(const rc3ds_state *state, uint32_t index)
{
    return state->watches[index].name;
}
