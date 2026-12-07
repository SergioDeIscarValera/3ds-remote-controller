#ifndef RC3DS_CTR_DIRECTORY_H
#define RC3DS_CTR_DIRECTORY_H

#include "rc3ds/file_system.h"

#include <3ds.h>

#define CTR_DIRECTORY_BATCH 16

/* Lists SD card directories through the FS service, which gives each entry's
   kind and size with its name; stdio would need one stat per entry. */
typedef struct {
    FS_Archive archive;
    Handle handle;
    FS_DirectoryEntry batch[CTR_DIRECTORY_BATCH];
    u32 count;
    u32 next;
} ctr_directory_state;

rc3ds_directory_reader ctr_directory_reader(ctr_directory_state *state);

#endif
