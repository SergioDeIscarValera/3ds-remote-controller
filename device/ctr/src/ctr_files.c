#include "rc3ds/ctr_files.h"

#include "rc3ds/messages.h"

#include <string.h>

#define PARTIAL_SUFFIX ".rc3ds-part"
#define UNITS_CAPACITY (RC3DS_PATH_CAPACITY + sizeof PARTIAL_SUFFIX)
/* Of a path with its end. The kernel panics when the FS service is given one of 534 bytes,
   and seems to take 512. */
#define UNITS_MAX 254u
#define NO_ROOM_LEFT ((rc3ds_platform_result)0x086044D2)
#define TOO_LONG ((rc3ds_platform_result)0xE0E046BF)
#define NOT_UNICODE                                                                                \
    ((rc3ds_platform_result)MAKERESULT(RL_PERMANENT, RS_INVALIDARG, RM_APPLICATION,                \
                                       RD_INVALID_COMBINATION))

typedef struct {
    u16 units[UNITS_CAPACITY];
    FS_Path path;
} card_path;

static rc3ds_platform_result make_path(card_path *out, const char *path, const char *suffix)
{
    ssize_t length = utf8_to_utf16(out->units, (const uint8_t *)path, RC3DS_PATH_MAX_LENGTH);
    if (length < 0)
        return NOT_UNICODE;
    size_t units = (size_t)length;
    if (units + strlen(suffix) >= UNITS_MAX)
        return TOO_LONG;
    do
        out->units[units++] = (u16)*suffix;
    while (*suffix++ != '\0');
    out->path = (FS_Path){PATH_UTF16, units * sizeof out->units[0], out->units};
    return RC3DS_PLATFORM_OK;
}

static FS_Path whole_card(void)
{
    return fsMakePath(PATH_EMPTY, "");
}

static Result open_file(Handle *file, const card_path *path, u32 flags)
{
    return FSUSER_OpenFileDirectly(file, ARCHIVE_SDMC, whole_card(), path->path, flags, 0);
}

static void delete_partial(const ctr_files *state)
{
    FS_Archive card;
    card_path partial;

    if (make_path(&partial, state->path, PARTIAL_SUFFIX) != RC3DS_PLATFORM_OK ||
        R_FAILED(FSUSER_OpenArchive(&card, ARCHIVE_SDMC, whole_card())))
        return;
    FSUSER_DeleteFile(card, partial.path);
    FSUSER_CloseArchive(card);
}

static rc3ds_platform_result write_begin(void *context, const char *path)
{
    ctr_files *state = context;
    card_path partial;

    rc3ds_platform_result made = make_path(&partial, path, PARTIAL_SUFFIX);
    if (made != RC3DS_PLATFORM_OK)
        return made;
    Result result = open_file(&state->writing, &partial, FS_OPEN_WRITE | FS_OPEN_CREATE);
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    strcpy(state->path, path);
    state->written = 0;
    result = FSFILE_SetSize(state->writing, 0);
    if (R_FAILED(result)) {
        FSFILE_Close(state->writing);
        delete_partial(state);
    }
    return (rc3ds_platform_result)result;
}

static rc3ds_platform_result write_data(void *context, const uint8_t *data, size_t size)
{
    ctr_files *state = context;
    u32 written = 0;

    Result result = FSFILE_Write(state->writing, &written, state->written, data, size, 0);
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    state->written += written;
    return written == size ? RC3DS_PLATFORM_OK : NO_ROOM_LEFT;
}

/* The console's rename does not replace a file, so make room and try again. */
static Result move_into_place(const card_path *from, const card_path *to)
{
    FS_Archive card;

    Result result = FSUSER_OpenArchive(&card, ARCHIVE_SDMC, whole_card());
    if (R_FAILED(result))
        return result;
    result = FSUSER_RenameFile(card, from->path, card, to->path);
    if (R_FAILED(result) && R_SUCCEEDED(FSUSER_DeleteFile(card, to->path)))
        result = FSUSER_RenameFile(card, from->path, card, to->path);
    FSUSER_CloseArchive(card);
    return result;
}

static rc3ds_platform_result write_finish(void *context)
{
    ctr_files *state = context;
    card_path partial;
    card_path target;

    Result result = FSFILE_Close(state->writing);
    state->writing = 0;
    make_path(&partial, state->path, PARTIAL_SUFFIX);
    make_path(&target, state->path, "");
    if (R_SUCCEEDED(result))
        result = move_into_place(&partial, &target);
    return R_SUCCEEDED(result) ? RC3DS_PLATFORM_OK : (rc3ds_platform_result)result;
}

static void write_abort(void *context)
{
    ctr_files *state = context;
    if (state->writing != 0)
        FSFILE_Close(state->writing);
    state->writing = 0;
    delete_partial(state);
}

/* Opens the file for each part of it: the game may want to write it in between. */
static rc3ds_platform_result read_data(void *context, const char *path, uint32_t offset,
                                       uint8_t *out, size_t capacity, size_t *read,
                                       uint32_t *file_size)
{
    (void)context;
    card_path full;
    Handle file;
    u64 size = 0;
    u32 got = 0;

    *read = 0;
    rc3ds_platform_result made = make_path(&full, path, "");
    if (made != RC3DS_PLATFORM_OK)
        return made;
    Result result = open_file(&file, &full, FS_OPEN_READ);
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    result = FSFILE_GetSize(file, &size);
    if (R_SUCCEEDED(result) && offset < size)
        result = FSFILE_Read(file, &got, offset, out, capacity);
    FSFILE_Close(file);
    *read = got;
    *file_size = size > UINT32_MAX ? UINT32_MAX : (uint32_t)size;
    return R_SUCCEEDED(result) ? RC3DS_PLATFORM_OK : (rc3ds_platform_result)result;
}

static bool is_directory(FS_Archive card, FS_Path path)
{
    Handle directory;
    if (R_FAILED(FSUSER_OpenDirectory(&directory, card, path)))
        return false;
    FSDIR_Close(directory);
    return true;
}

static Result delete_file_or_directory(FS_Archive card, FS_Path path)
{
    return is_directory(card, path) ? FSUSER_DeleteDirectory(card, path)
                                    : FSUSER_DeleteFile(card, path);
}

static Result make_directory(FS_Archive card, FS_Path path)
{
    return FSUSER_CreateDirectory(card, path, 0);
}

static rc3ds_platform_result change(const char *path, Result (*how)(FS_Archive, FS_Path))
{
    FS_Archive card;
    card_path full;

    rc3ds_platform_result made = make_path(&full, path, "");
    if (made != RC3DS_PLATFORM_OK)
        return made;
    Result result = FSUSER_OpenArchive(&card, ARCHIVE_SDMC, whole_card());
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    result = how(card, full.path);
    FSUSER_CloseArchive(card);
    return R_SUCCEEDED(result) ? RC3DS_PLATFORM_OK : (rc3ds_platform_result)result;
}

static rc3ds_platform_result remove_path(void *context, const char *path)
{
    (void)context;
    return change(path, delete_file_or_directory);
}

static rc3ds_platform_result create_directory(void *context, const char *path)
{
    (void)context;
    return change(path, make_directory);
}

static rc3ds_platform_result list_open(void *context, const char *path)
{
    ctr_files *state = context;
    card_path full;

    rc3ds_platform_result made = make_path(&full, path, "");
    if (made != RC3DS_PLATFORM_OK)
        return made;
    Result result = FSUSER_OpenArchive(&state->archive, ARCHIVE_SDMC, whole_card());
    if (R_FAILED(result))
        return (rc3ds_platform_result)result;
    result = FSUSER_OpenDirectory(&state->listing, state->archive, full.path);
    if (R_FAILED(result)) {
        FSUSER_CloseArchive(state->archive);
        return (rc3ds_platform_result)result;
    }
    state->count = 0;
    state->next = 0;
    return RC3DS_PLATFORM_OK;
}

static bool refill(ctr_files *state)
{
    state->next = 0;
    if (R_FAILED(FSDIR_Read(state->listing, &state->count, CTR_FILES_BATCH, state->batch)))
        state->count = 0;
    return state->count > 0;
}

static bool list_next(void *context, rc3ds_entry_info *entry)
{
    ctr_files *state = context;

    if (state->next == state->count && !refill(state))
        return false;
    const FS_DirectoryEntry *found = &state->batch[state->next++];
    bool directory = (found->attributes & FS_ATTRIBUTE_DIRECTORY) != 0;

    /* A long name is cut at a whole character, short of the last byte, so
       clearing first keeps the cut name terminated. */
    memset(entry->name, 0, sizeof entry->name);
    utf16_to_utf8((uint8_t *)entry->name, found->name, sizeof entry->name - 1);
    entry->kind = directory ? RC3DS_ENTRY_KIND_DIRECTORY : RC3DS_ENTRY_KIND_FILE;
    entry->size = directory                      ? 0
                  : found->fileSize > UINT32_MAX ? UINT32_MAX
                                                 : (uint32_t)found->fileSize;
    return true;
}

static void list_close(void *context)
{
    ctr_files *state = context;
    FSDIR_Close(state->listing);
    FSUSER_CloseArchive(state->archive);
}

rc3ds_file_system ctr_file_system(ctr_files *state)
{
    return (rc3ds_file_system){
        .context = state,
        .write_begin = write_begin,
        .write = write_data,
        .write_finish = write_finish,
        .write_abort = write_abort,
        .read = read_data,
        .remove = remove_path,
        .make_directory = create_directory,
        .directories = {state, list_open, list_next, list_close},
    };
}
