#include "ctr_directory.h"

#include "rc3ds/messages.h"
#include "rc3ds/path.h"

#include <string.h>

static rc3ds_platform_result open_directory(void *context, const char *path)
{
    ctr_directory_state *state = context;
    u16 wide[RC3DS_PATH_CAPACITY];
    ssize_t units = utf8_to_utf16(wide, (const uint8_t *)path, RC3DS_PATH_CAPACITY - 1);

    if (units < 0)
        return (rc3ds_platform_result)MAKERESULT(RL_PERMANENT, RS_INVALIDARG, RM_APPLICATION,
                                                 RD_INVALID_COMBINATION);
    wide[units] = 0;

    Result result = FSUSER_OpenArchive(&state->archive, ARCHIVE_SDMC, fsMakePath(PATH_EMPTY, ""));
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    FS_Path directory = {PATH_UTF16, (u32)((size_t)(units + 1) * sizeof(u16)), wide};
    result = FSUSER_OpenDirectory(&state->handle, state->archive, directory);
    if (R_FAILED(result)) {
        FSUSER_CloseArchive(state->archive);
        return (rc3ds_platform_result)result;
    }
    state->count = 0;
    state->next = 0;
    return RC3DS_PLATFORM_OK;
}

static bool refill(ctr_directory_state *state)
{
    state->next = 0;
    if (R_FAILED(FSDIR_Read(state->handle, &state->count, CTR_DIRECTORY_BATCH, state->batch)))
        state->count = 0;
    return state->count > 0;
}

static bool next_entry(void *context, rc3ds_entry_info *entry)
{
    ctr_directory_state *state = context;

    if (state->next == state->count && !refill(state))
        return false;
    const FS_DirectoryEntry *found = &state->batch[state->next++];
    bool is_directory = (found->attributes & FS_ATTRIBUTE_DIRECTORY) != 0;

    /* A long name is cut at a whole character, short of the last byte, so
       clearing first keeps the cut name terminated. */
    memset(entry->name, 0, sizeof entry->name);
    utf16_to_utf8((uint8_t *)entry->name, found->name, sizeof entry->name - 1);
    entry->kind = is_directory ? RC3DS_ENTRY_KIND_DIRECTORY : RC3DS_ENTRY_KIND_FILE;
    entry->size = is_directory                   ? 0
                  : found->fileSize > UINT32_MAX ? UINT32_MAX
                                                 : (uint32_t)found->fileSize;
    return true;
}

static void close_directory(void *context)
{
    ctr_directory_state *state = context;
    FSDIR_Close(state->handle);
    FSUSER_CloseArchive(state->archive);
}

rc3ds_directory_reader ctr_directory_reader(ctr_directory_state *state)
{
    return (rc3ds_directory_reader){
        .context = state,
        .open = open_directory,
        .next = next_entry,
        .close = close_directory,
    };
}
