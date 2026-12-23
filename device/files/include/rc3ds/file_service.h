#ifndef RC3DS_FILE_SERVICE_H
#define RC3DS_FILE_SERVICE_H

#include "rc3ds/file_system.h"
#include "rc3ds/server.h"

#include <stdbool.h>
#include <stddef.h>

#define RC3DS_FILE_ROUTE_COUNT 8
#define RC3DS_FILE_READ_MAX (RC3DS_FRAME_MAX_PAYLOAD - 4u)

typedef struct {
    const rc3ds_file_system *files;
    bool writing;
    uint32_t announced_size;
    uint32_t received;
    uint8_t *buffer;
    size_t capacity;
    rc3ds_route routes[RC3DS_FILE_ROUTE_COUNT];
} rc3ds_file_service;

/* The file system and the buffer must outlive the service. The buffer holds what one reply
   carries, only while a request is served: more than RC3DS_FRAME_MAX_PAYLOAD is of no use. */
void rc3ds_file_service_init(rc3ds_file_service *service, const rc3ds_file_system *files,
                             uint8_t *buffer, size_t capacity);

/* Abandons a write the client left unfinished. */
void rc3ds_file_service_connection_closed(rc3ds_file_service *service);

#endif
