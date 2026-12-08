#define _POSIX_C_SOURCE 200809L

#include "stdio_file_system.h"

#include "rc3ds/messages.h"

#include <errno.h>
#include <string.h>
#include <sys/stat.h>

#define PARTIAL_SUFFIX ".rc3ds-part"
#define DIRECTORY_MODE 0777

static rc3ds_platform_result last_error(void)
{
    return errno != 0 ? (rc3ds_platform_result)errno : (rc3ds_platform_result)EIO;
}

static uint32_t clamped_size(const struct stat *status)
{
    uint64_t size = (uint64_t)status->st_size;
    return size > UINT32_MAX ? UINT32_MAX : (uint32_t)size;
}

static bool join(char out[RC3DS_STDIO_PATH_CAPACITY], const char *first, const char *second,
                 const char *third)
{
    int length = snprintf(out, RC3DS_STDIO_PATH_CAPACITY, "%s%s%s", first, second, third);
    if (length >= 0 && length < (int)RC3DS_STDIO_PATH_CAPACITY)
        return true;
    errno = ENAMETOOLONG;
    return false;
}

static rc3ds_platform_result write_begin(void *context, const char *path)
{
    rc3ds_stdio_files *state = context;

    if (!join(state->target, state->root, path, "") ||
        !join(state->partial, state->root, path, PARTIAL_SUFFIX))
        return last_error();
    errno = 0;
    state->writing = fopen(state->partial, "wb");
    return state->writing != NULL ? RC3DS_PLATFORM_OK : last_error();
}

static rc3ds_platform_result write_data(void *context, const uint8_t *data, size_t size)
{
    rc3ds_stdio_files *state = context;
    errno = 0;
    return fwrite(data, 1, size, state->writing) == size ? RC3DS_PLATFORM_OK : last_error();
}

/* The console's rename does not replace an existing file, so make room and try again. */
static bool move_into_place(const char *from, const char *to)
{
    struct stat existing;

    if (rename(from, to) == 0)
        return true;
    return stat(to, &existing) == 0 && S_ISREG(existing.st_mode) && remove(to) == 0 &&
           rename(from, to) == 0;
}

static rc3ds_platform_result write_finish(void *context)
{
    rc3ds_stdio_files *state = context;
    FILE *written = state->writing;

    state->writing = NULL;
    errno = 0;
    if (fclose(written) != 0 || !move_into_place(state->partial, state->target)) {
        rc3ds_platform_result failure = last_error();
        remove(state->partial);
        return failure;
    }
    return RC3DS_PLATFORM_OK;
}

static void write_abort(void *context)
{
    rc3ds_stdio_files *state = context;
    if (state->writing != NULL)
        fclose(state->writing);
    state->writing = NULL;
    remove(state->partial);
}

/* Unbuffered, a chunk is one read of the card instead of many small ones. */
static rc3ds_platform_result read_data(void *context, const char *path, uint32_t offset,
                                       uint8_t *out, size_t capacity, size_t *read,
                                       uint32_t *file_size)
{
    const rc3ds_stdio_files *state = context;
    char full[RC3DS_STDIO_PATH_CAPACITY];
    struct stat status;

    *read = 0;
    errno = 0;
    if (!join(full, state->root, path, ""))
        return last_error();
    FILE *file = fopen(full, "rb");
    if (file == NULL) {
        rc3ds_platform_result failure = last_error();
        bool directory = stat(full, &status) == 0 && S_ISDIR(status.st_mode);
        return directory ? (rc3ds_platform_result)EISDIR : failure;
    }
    rc3ds_platform_result result = RC3DS_PLATFORM_OK;
    if (fstat(fileno(file), &status) != 0)
        result = last_error();
    else if (S_ISDIR(status.st_mode))
        result = (rc3ds_platform_result)EISDIR;
    else {
        *file_size = clamped_size(&status);
        setvbuf(file, NULL, _IONBF, 0);
        if (offset < *file_size && fseek(file, (long)offset, SEEK_SET) == 0)
            *read = fread(out, 1, capacity, file);
        if (ferror(file))
            result = last_error();
    }
    fclose(file);
    return result;
}

static rc3ds_platform_result list_open(void *context, const char *path)
{
    rc3ds_stdio_files *state = context;

    errno = 0;
    if (!join(state->listed, state->root, path, ""))
        return last_error();
    state->listing = opendir(state->listed);
    return state->listing != NULL ? RC3DS_PLATFORM_OK : last_error();
}

static bool is_self_or_parent(const char *name)
{
    return strcmp(name, ".") == 0 || strcmp(name, "..") == 0;
}

static bool list_next(void *context, rc3ds_entry_info *entry)
{
    rc3ds_stdio_files *state = context;
    const char *separator = state->listed[strlen(state->listed) - 1] == '/' ? "" : "/";
    char full[RC3DS_STDIO_PATH_CAPACITY];
    const struct dirent *found;
    struct stat status;

    do {
        found = readdir(state->listing);
    } while (found != NULL && is_self_or_parent(found->d_name));
    if (found == NULL)
        return false;

    snprintf(entry->name, sizeof entry->name, "%s", found->d_name);
    entry->kind = RC3DS_ENTRY_KIND_FILE;
    entry->size = 0;
    if (join(full, state->listed, separator, found->d_name) && stat(full, &status) == 0) {
        entry->kind = S_ISDIR(status.st_mode) ? RC3DS_ENTRY_KIND_DIRECTORY : RC3DS_ENTRY_KIND_FILE;
        entry->size = S_ISDIR(status.st_mode) ? 0 : clamped_size(&status);
    }
    return true;
}

static void list_close(void *context)
{
    rc3ds_stdio_files *state = context;
    closedir(state->listing);
    state->listing = NULL;
}

static rc3ds_platform_result remove_path(void *context, const char *path)
{
    const rc3ds_stdio_files *state = context;
    char full[RC3DS_STDIO_PATH_CAPACITY];

    errno = 0;
    if (!join(full, state->root, path, ""))
        return last_error();
    return remove(full) == 0 ? RC3DS_PLATFORM_OK : last_error();
}

static rc3ds_platform_result make_directory(void *context, const char *path)
{
    const rc3ds_stdio_files *state = context;
    char full[RC3DS_STDIO_PATH_CAPACITY];

    errno = 0;
    if (!join(full, state->root, path, ""))
        return last_error();
    return mkdir(full, DIRECTORY_MODE) == 0 ? RC3DS_PLATFORM_OK : last_error();
}

rc3ds_file_system rc3ds_stdio_file_system(rc3ds_stdio_files *state)
{
    return (rc3ds_file_system){
        .context = state,
        .write_begin = write_begin,
        .write = write_data,
        .write_finish = write_finish,
        .write_abort = write_abort,
        .read = read_data,
        .remove = remove_path,
        .make_directory = make_directory,
        .directories =
            {
                .context = state,
                .open = list_open,
                .next = list_next,
                .close = list_close,
            },
    };
}
