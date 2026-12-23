#ifndef RC3DS_FILE_SYSTEM_H
#define RC3DS_FILE_SYSTEM_H

#include "rc3ds/platform_result.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RC3DS_NAME_CAPACITY 256

typedef struct {
    uint8_t kind;
    uint32_t size;
    char name[RC3DS_NAME_CAPACITY];
} rc3ds_entry_info;

/* Paths reaching these functions are already valid, NUL-terminated SD card paths. */
typedef struct {
    void *context;
    rc3ds_platform_result (*open)(void *context, const char *path);
    /* Returns false once every entry has been given; never gives "." or "..". */
    bool (*next)(void *context, rc3ds_entry_info *entry);
    void (*close)(void *context);
} rc3ds_directory_reader;

typedef struct {
    void *context;
    /* Data goes to a temporary file that replaces path when the write finishes. */
    rc3ds_platform_result (*write_begin)(void *context, const char *path);
    rc3ds_platform_result (*write)(void *context, const uint8_t *data, size_t size);
    rc3ds_platform_result (*write_finish)(void *context);
    void (*write_abort)(void *context);
    /* Reads up to capacity bytes from offset; *read is 0 at or past the end. */
    rc3ds_platform_result (*read)(void *context, const char *path, uint32_t offset, uint8_t *out,
                                  size_t capacity, size_t *read, uint32_t *file_size);
    /* Removes a file or an empty directory. */
    rc3ds_platform_result (*remove)(void *context, const char *path);
    rc3ds_platform_result (*make_directory)(void *context, const char *path);
    rc3ds_directory_reader directories;
} rc3ds_file_system;

#endif
