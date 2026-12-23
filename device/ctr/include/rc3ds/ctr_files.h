#ifndef RC3DS_CTR_FILES_H
#define RC3DS_CTR_FILES_H

#include "rc3ds/file_system.h"
#include "rc3ds/path.h"

#include <3ds.h>

#define CTR_FILES_BATCH 4

/* The SD card through the FS service alone. It takes nothing from the heap nor from newlib's
   files, which belong to the game that it may run in. */
typedef struct {
    char path[RC3DS_PATH_CAPACITY];
    Handle writing;
    u64 written;
    FS_Archive archive;
    Handle listing;
    FS_DirectoryEntry batch[CTR_FILES_BATCH];
    u32 count;
    u32 next;
} ctr_files;

rc3ds_file_system ctr_file_system(ctr_files *state);

#endif
