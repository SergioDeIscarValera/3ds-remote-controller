#include "rc3ds/file_service.h"

#include "rc3ds/messages.h"
#include "rc3ds/path.h"

#include <string.h>

#define LISTING_HEADER_SIZE 1u

static void abandon_write(rc3ds_file_service *service)
{
    if (!service->writing)
        return;
    service->files->write_abort(service->files->context);
    service->writing = false;
}

static bool require_path(const rc3ds_request *request, rc3ds_span path,
                         char out[RC3DS_PATH_CAPACITY])
{
    if (rc3ds_path_copy(path, out))
        return true;
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT, "not a valid SD card path");
    return false;
}

static bool require_write(const rc3ds_file_service *service, const rc3ds_request *request)
{
    if (service->writing)
        return true;
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no file write in progress");
    return false;
}

static void handle_write_begin(void *context, const rc3ds_request *request)
{
    rc3ds_file_service *service = context;
    rc3ds_file_write_begin_request begin;
    char path[RC3DS_PATH_CAPACITY];

    if (!rc3ds_request_decode(request, &RC3DS_FILE_WRITE_BEGIN_REQUEST_LAYOUT, &begin) ||
        !require_path(request, begin.path, path))
        return;
    if (service->writing) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "a file write is in progress");
        return;
    }
    rc3ds_platform_result result = service->files->write_begin(service->files->context, path);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(request, result, "could not create the file");
        return;
    }

    service->writing = true;
    service->announced_size = begin.size;
    service->received = 0;
    rc3ds_request_reply(request, &RC3DS_FILE_WRITE_BEGIN_RESPONSE_LAYOUT, NULL);
}

static void handle_write_chunk(void *context, const rc3ds_request *request)
{
    rc3ds_file_service *service = context;
    rc3ds_file_write_chunk_request chunk;

    if (!rc3ds_request_decode(request, &RC3DS_FILE_WRITE_CHUNK_REQUEST_LAYOUT, &chunk) ||
        !require_write(service, request))
        return;
    if (chunk.data.length > service->announced_size - service->received) {
        abandon_write(service);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "more data than announced");
        return;
    }
    rc3ds_platform_result result =
        service->files->write(service->files->context, chunk.data.data, chunk.data.length);
    if (result != RC3DS_PLATFORM_OK) {
        abandon_write(service);
        rc3ds_request_fail_platform(request, result, "could not write the file");
        return;
    }

    service->received += chunk.data.length;
    rc3ds_file_write_chunk_response response = {.received = service->received};
    rc3ds_request_reply(request, &RC3DS_FILE_WRITE_CHUNK_RESPONSE_LAYOUT, &response);
}

static void handle_write_finish(void *context, const rc3ds_request *request)
{
    rc3ds_file_service *service = context;

    if (!rc3ds_request_decode(request, &RC3DS_FILE_WRITE_FINISH_REQUEST_LAYOUT, NULL) ||
        !require_write(service, request))
        return;
    if (service->received != service->announced_size) {
        abandon_write(service);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "less data than announced");
        return;
    }
    rc3ds_platform_result result = service->files->write_finish(service->files->context);
    if (result != RC3DS_PLATFORM_OK) {
        abandon_write(service);
        rc3ds_request_fail_platform(request, result, "could not finish the file");
        return;
    }

    service->writing = false;
    rc3ds_request_reply(request, &RC3DS_FILE_WRITE_FINISH_RESPONSE_LAYOUT, NULL);
}

static void handle_write_abort(void *context, const rc3ds_request *request)
{
    if (!rc3ds_request_decode(request, &RC3DS_FILE_WRITE_ABORT_REQUEST_LAYOUT, NULL))
        return;
    abandon_write(context);
    rc3ds_request_reply(request, &RC3DS_FILE_WRITE_ABORT_RESPONSE_LAYOUT, NULL);
}

static size_t smaller(size_t one, size_t other)
{
    return one < other ? one : other;
}

static void handle_read(void *context, const rc3ds_request *request)
{
    rc3ds_file_service *service = context;
    rc3ds_file_read_request read;
    char path[RC3DS_PATH_CAPACITY];
    size_t length = 0;
    uint32_t file_size = 0;

    if (!rc3ds_request_decode(request, &RC3DS_FILE_READ_REQUEST_LAYOUT, &read) ||
        !require_path(request, read.path, path))
        return;
    size_t capacity = smaller(read.length, smaller(service->capacity, RC3DS_FILE_READ_MAX));
    rc3ds_platform_result result = service->files->read(
        service->files->context, path, read.offset, service->buffer, capacity, &length, &file_size);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(request, result, "could not read the file");
        return;
    }

    rc3ds_file_read_response response = {
        .file_size = file_size,
        .data = {service->buffer, (uint32_t)length},
    };
    rc3ds_request_reply(request, &RC3DS_FILE_READ_RESPONSE_LAYOUT, &response);
}

static uint32_t name_length(const rc3ds_entry_info *entry)
{
    const char *end = memchr(entry->name, '\0', sizeof entry->name);
    return (uint32_t)(end == NULL ? sizeof entry->name : (size_t)(end - entry->name));
}

/* Returns true when the listing reached its end, false when the buffer filled up first. */
static bool collect_entries(rc3ds_file_service *service, uint32_t start, size_t *used)
{
    const rc3ds_directory_reader *directories = &service->files->directories;
    const size_t capacity = service->capacity - LISTING_HEADER_SIZE;
    rc3ds_entry_info entry;

    for (uint32_t skipped = 0; skipped < start; skipped++) {
        if (!directories->next(directories->context, &entry))
            return true;
    }
    while (directories->next(directories->context, &entry)) {
        rc3ds_directory_entry record = {
            .kind = entry.kind,
            .size = entry.size,
            .name = {(const uint8_t *)entry.name, name_length(&entry)},
        };
        size_t written = 0;
        if (rc3ds_message_encode(&RC3DS_DIRECTORY_ENTRY_LAYOUT, &record, service->buffer + *used,
                                 capacity - *used, &written) != RC3DS_MESSAGE_OK)
            return false;
        *used += written;
    }
    return true;
}

static void handle_list(void *context, const rc3ds_request *request)
{
    rc3ds_file_service *service = context;
    rc3ds_directory_list_request list;
    char path[RC3DS_PATH_CAPACITY];
    size_t used = 0;

    if (!rc3ds_request_decode(request, &RC3DS_DIRECTORY_LIST_REQUEST_LAYOUT, &list) ||
        !require_path(request, list.path, path))
        return;
    const rc3ds_directory_reader *directories = &service->files->directories;
    rc3ds_platform_result result = directories->open(directories->context, path);
    if (result != RC3DS_PLATFORM_OK) {
        rc3ds_request_fail_platform(request, result, "could not open the directory");
        return;
    }
    bool complete = collect_entries(service, list.start, &used);
    directories->close(directories->context);

    rc3ds_directory_list_response response = {
        .complete = complete,
        .entries = {service->buffer, (uint32_t)used},
    };
    rc3ds_request_reply(request, &RC3DS_DIRECTORY_LIST_RESPONSE_LAYOUT, &response);
}

static void handle_remove(void *context, const rc3ds_request *request)
{
    const rc3ds_file_system *files = ((rc3ds_file_service *)context)->files;
    rc3ds_path_delete_request removal;
    char path[RC3DS_PATH_CAPACITY];

    if (!rc3ds_request_decode(request, &RC3DS_PATH_DELETE_REQUEST_LAYOUT, &removal) ||
        !require_path(request, removal.path, path))
        return;
    rc3ds_platform_result result = files->remove(files->context, path);
    if (result != RC3DS_PLATFORM_OK)
        rc3ds_request_fail_platform(request, result, "could not delete the path");
    else
        rc3ds_request_reply(request, &RC3DS_PATH_DELETE_RESPONSE_LAYOUT, NULL);
}

static void handle_make_directory(void *context, const rc3ds_request *request)
{
    const rc3ds_file_system *files = ((rc3ds_file_service *)context)->files;
    rc3ds_directory_create_request creation;
    char path[RC3DS_PATH_CAPACITY];

    if (!rc3ds_request_decode(request, &RC3DS_DIRECTORY_CREATE_REQUEST_LAYOUT, &creation) ||
        !require_path(request, creation.path, path))
        return;
    rc3ds_platform_result result = files->make_directory(files->context, path);
    if (result != RC3DS_PLATFORM_OK)
        rc3ds_request_fail_platform(request, result, "could not create the directory");
    else
        rc3ds_request_reply(request, &RC3DS_DIRECTORY_CREATE_RESPONSE_LAYOUT, NULL);
}

void rc3ds_file_service_init(rc3ds_file_service *service, const rc3ds_file_system *files,
                             uint8_t *buffer, size_t capacity)
{
    const rc3ds_route routes[RC3DS_FILE_ROUTE_COUNT] = {
        {RC3DS_TYPE_FILE_WRITE_BEGIN, handle_write_begin, service},
        {RC3DS_TYPE_FILE_WRITE_CHUNK, handle_write_chunk, service},
        {RC3DS_TYPE_FILE_WRITE_FINISH, handle_write_finish, service},
        {RC3DS_TYPE_FILE_WRITE_ABORT, handle_write_abort, service},
        {RC3DS_TYPE_FILE_READ, handle_read, service},
        {RC3DS_TYPE_DIRECTORY_LIST, handle_list, service},
        {RC3DS_TYPE_PATH_DELETE, handle_remove, service},
        {RC3DS_TYPE_DIRECTORY_CREATE, handle_make_directory, service},
    };

    service->files = files;
    service->buffer = buffer;
    service->capacity = capacity;
    service->writing = false;
    service->announced_size = 0;
    service->received = 0;
    memcpy(service->routes, routes, sizeof routes);
}

void rc3ds_file_service_connection_closed(rc3ds_file_service *service)
{
    abandon_write(service);
}
