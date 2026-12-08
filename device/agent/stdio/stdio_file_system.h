#ifndef RC3DS_STDIO_FILE_SYSTEM_H
#define RC3DS_STDIO_FILE_SYSTEM_H

#include "rc3ds/file_system.h"
#include "rc3ds/path.h"

#include <dirent.h>
#include <stdio.h>

#define RC3DS_STDIO_ROOT_MAX_LENGTH 512
#define RC3DS_STDIO_PATH_CAPACITY (RC3DS_STDIO_ROOT_MAX_LENGTH + RC3DS_PATH_CAPACITY + 16)

/* The SD card through stdio and dirent, under root: "sdmc:" on the console, a
   directory on a host. Failures are reported as errno values. */
typedef struct {
    const char *root;
    FILE *writing;
    char target[RC3DS_STDIO_PATH_CAPACITY];
    char partial[RC3DS_STDIO_PATH_CAPACITY];
    DIR *listing;
    char listed[RC3DS_STDIO_PATH_CAPACITY];
} rc3ds_stdio_files;

rc3ds_file_system rc3ds_stdio_file_system(rc3ds_stdio_files *state);

#endif
