#include "check.h"
#include "rc3ds/file_service.h"
#include "rc3ds/messages.h"
#include "rc3ds/path.h"

#include <stdio.h>
#include <string.h>

enum {
    SINK_CAPACITY = 3 * RC3DS_SERVER_OUTGOING_SIZE,
    WRITTEN_CAPACITY = 64,
    MAX_ENTRIES = 400,
    LONG_NAME_LENGTH = 200,
    REQUEST_CAPACITY = 512,
    SMALL_BUFFER = 1024,
};

static const uint32_t PLATFORM_FAILURE = 0xC8804478;

typedef struct {
    rc3ds_platform_result begin_result;
    rc3ds_platform_result finish_result;
    rc3ds_platform_result read_result;
    rc3ds_platform_result list_result;
    rc3ds_platform_result change_result;
    char path[RC3DS_PATH_CAPACITY];
    uint8_t written[WRITTEN_CAPACITY];
    size_t written_size;
    int finishes;
    int aborts;
    const char *content;
    size_t read_capacity;
    rc3ds_entry_info entries[MAX_ENTRIES];
    size_t entry_count;
    size_t next_entry;
    int opens;
    int closes;
} fake_files;

typedef struct {
    uint8_t bytes[SINK_CAPACITY];
    size_t size;
    size_t read_position;
} sink;

typedef struct {
    fake_files fake;
    rc3ds_file_system files;
    rc3ds_file_service service;
    uint8_t buffer[RC3DS_FRAME_MAX_PAYLOAD];
    rc3ds_server server;
    sink written;
} fixture;

typedef struct {
    rc3ds_frame_header header;
    const uint8_t *payload;
} response;

static rc3ds_platform_result fake_write_begin(void *context, const char *path)
{
    fake_files *fake = context;
    snprintf(fake->path, sizeof fake->path, "%s", path);
    fake->written_size = 0;
    return fake->begin_result;
}

static rc3ds_platform_result fake_write(void *context, const uint8_t *data, size_t size)
{
    fake_files *fake = context;
    memcpy(fake->written + fake->written_size, data, size);
    fake->written_size += size;
    return RC3DS_PLATFORM_OK;
}

static rc3ds_platform_result fake_write_finish(void *context)
{
    fake_files *fake = context;
    fake->finishes++;
    return fake->finish_result;
}

static void fake_write_abort(void *context)
{
    ((fake_files *)context)->aborts++;
}

static rc3ds_platform_result fake_read(void *context, const char *path, uint32_t offset,
                                       uint8_t *out, size_t capacity, size_t *read,
                                       uint32_t *file_size)
{
    fake_files *fake = context;
    size_t size = strlen(fake->content);
    snprintf(fake->path, sizeof fake->path, "%s", path);
    fake->read_capacity = capacity;
    *file_size = (uint32_t)size;
    *read = 0;
    if (offset < size) {
        *read = size - offset < capacity ? size - offset : capacity;
        memcpy(out, fake->content + offset, *read);
    }
    return fake->read_result;
}

static rc3ds_platform_result fake_list_open(void *context, const char *path)
{
    fake_files *fake = context;
    snprintf(fake->path, sizeof fake->path, "%s", path);
    if (fake->list_result != RC3DS_PLATFORM_OK)
        return fake->list_result;
    fake->opens++;
    fake->next_entry = 0;
    return RC3DS_PLATFORM_OK;
}

static bool fake_list_next(void *context, rc3ds_entry_info *entry)
{
    fake_files *fake = context;
    if (fake->next_entry == fake->entry_count)
        return false;
    *entry = fake->entries[fake->next_entry++];
    return true;
}

static void fake_list_close(void *context)
{
    ((fake_files *)context)->closes++;
}

static rc3ds_platform_result fake_change(void *context, const char *path)
{
    fake_files *fake = context;
    snprintf(fake->path, sizeof fake->path, "%s", path);
    return fake->change_result;
}

static bool write_to_sink(void *context, const uint8_t *data, size_t size)
{
    sink *out = context;
    if (out->size + size > SINK_CAPACITY)
        return false;
    memcpy(out->bytes + out->size, data, size);
    out->size += size;
    return true;
}

static fixture *start(void)
{
    static fixture test;
    static uint8_t incoming[RC3DS_SERVER_INCOMING_SIZE];
    static uint8_t outgoing[RC3DS_SERVER_OUTGOING_SIZE];

    memset(&test, 0, sizeof test);
    test.fake.content = "";
    test.files = (rc3ds_file_system){
        .context = &test.fake,
        .write_begin = fake_write_begin,
        .write = fake_write,
        .write_finish = fake_write_finish,
        .write_abort = fake_write_abort,
        .read = fake_read,
        .remove = fake_change,
        .make_directory = fake_change,
        .directories =
            {
                .context = &test.fake,
                .open = fake_list_open,
                .next = fake_list_next,
                .close = fake_list_close,
            },
    };
    rc3ds_file_service_init(&test.service, &test.files, test.buffer, sizeof test.buffer);
    rc3ds_server_config config = {
        .routes = test.service.routes,
        .route_count = RC3DS_FILE_ROUTE_COUNT,
        .write = write_to_sink,
        .write_context = &test.written,
        .incoming = incoming,
        .outgoing = outgoing,
    };
    rc3ds_server_init(&test.server, &config);
    return &test;
}

static response call(fixture *test, const rc3ds_layout *layout, const void *message)
{
    uint8_t frame[RC3DS_FRAME_HEADER_SIZE + REQUEST_CAPACITY];
    size_t payload_length = 0;
    response reply = {0};
    sink *written = &test->written;

    rc3ds_message_encode(layout, message, frame + RC3DS_FRAME_HEADER_SIZE, REQUEST_CAPACITY,
                         &payload_length);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = layout->message_type,
        .request_id = 1,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    rc3ds_server_feed(&test->server, frame, RC3DS_FRAME_HEADER_SIZE + payload_length);

    rc3ds_frame_header_decode(written->bytes + written->read_position, &reply.header);
    reply.payload = written->bytes + written->read_position + RC3DS_FRAME_HEADER_SIZE;
    written->read_position += RC3DS_FRAME_HEADER_SIZE + reply.header.payload_length;
    return reply;
}

static rc3ds_span text(const char *value)
{
    return (rc3ds_span){(const uint8_t *)value, (uint32_t)strlen(value)};
}

static bool is_error(const response *reply, uint16_t code, uint32_t platform_result)
{
    rc3ds_error_response error = {0};
    return reply->header.type == RC3DS_TYPE_ERROR &&
           rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, reply->payload,
                                reply->header.payload_length, &error) == RC3DS_MESSAGE_OK &&
           error.code == code && error.platform_result == platform_result;
}

static bool is_empty_reply(const response *reply, uint16_t type)
{
    return reply->header.type == type && reply->header.payload_length == 0;
}

static response begin(fixture *test, const char *path, uint32_t size)
{
    rc3ds_file_write_begin_request request = {.path = text(path), .size = size};
    return call(test, &RC3DS_FILE_WRITE_BEGIN_REQUEST_LAYOUT, &request);
}

static response chunk(fixture *test, const char *data)
{
    rc3ds_file_write_chunk_request request = {.data = text(data)};
    return call(test, &RC3DS_FILE_WRITE_CHUNK_REQUEST_LAYOUT, &request);
}

static response finish(fixture *test)
{
    return call(test, &RC3DS_FILE_WRITE_FINISH_REQUEST_LAYOUT, NULL);
}

static response list(fixture *test, const char *path, uint32_t start_index)
{
    rc3ds_directory_list_request request = {.path = text(path), .start = start_index};
    return call(test, &RC3DS_DIRECTORY_LIST_REQUEST_LAYOUT, &request);
}

static rc3ds_directory_list_response listing(const response *reply)
{
    rc3ds_directory_list_response decoded = {0};
    CHECK(rc3ds_message_decode(&RC3DS_DIRECTORY_LIST_RESPONSE_LAYOUT, reply->payload,
                               reply->header.payload_length, &decoded) == RC3DS_MESSAGE_OK);
    return decoded;
}

static void add_entry(fake_files *fake, uint8_t kind, uint32_t size, const char *name)
{
    rc3ds_entry_info *entry = &fake->entries[fake->entry_count++];
    entry->kind = kind;
    entry->size = size;
    snprintf(entry->name, sizeof entry->name, "%s", name);
}

static void writes_a_file_sent_in_chunks(void)
{
    fixture *test = start();

    response reply = begin(test, "/3ds/game/save.bin", 6);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_FILE_WRITE_BEGIN));
    chunk(test, "abc");
    reply = chunk(test, "def");
    reply = finish(test);

    CHECK(is_empty_reply(&reply, RC3DS_TYPE_FILE_WRITE_FINISH));
    CHECK(strcmp(test->fake.path, "/3ds/game/save.bin") == 0);
    CHECK(test->fake.written_size == 6 && memcmp(test->fake.written, "abcdef", 6) == 0);
    CHECK(test->fake.finishes == 1 && test->fake.aborts == 0);
}

static void an_empty_file_needs_no_chunks(void)
{
    fixture *test = start();

    begin(test, "/empty", 0);
    response reply = finish(test);

    CHECK(is_empty_reply(&reply, RC3DS_TYPE_FILE_WRITE_FINISH));
    CHECK(test->fake.finishes == 1);
}

static void an_invalid_path_never_reaches_the_card(void)
{
    fixture *test = start();
    rc3ds_file_read_request read = {.path = text("/3ds/../.."), .length = 16};
    rc3ds_path_delete_request removal = {.path = text("sdmc:/boot.firm")};
    rc3ds_directory_create_request creation = {.path = text("/a//b")};

    response replies[] = {
        begin(test, "relative/path", 1),
        call(test, &RC3DS_FILE_READ_REQUEST_LAYOUT, &read),
        list(test, "/3ds/", 0),
        call(test, &RC3DS_PATH_DELETE_REQUEST_LAYOUT, &removal),
        call(test, &RC3DS_DIRECTORY_CREATE_REQUEST_LAYOUT, &creation),
    };

    for (size_t i = 0; i < sizeof replies / sizeof replies[0]; i++)
        CHECK(is_error(&replies[i], RC3DS_ERROR_CODE_INVALID_ARGUMENT, 0));
    CHECK(test->fake.path[0] == '\0');
}

static void more_data_than_announced_abandons_the_write(void)
{
    fixture *test = start();

    begin(test, "/f", 2);
    response reply = chunk(test, "abc");

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(test->fake.aborts == 1);
    reply = chunk(test, "a");
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
}

static void finishing_short_abandons_the_write(void)
{
    fixture *test = start();

    begin(test, "/f", 4);
    chunk(test, "ab");
    response reply = finish(test);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(test->fake.aborts == 1 && test->fake.finishes == 0);
}

static void one_write_at_a_time(void)
{
    fixture *test = start();

    begin(test, "/first", 1);
    response reply = begin(test, "/second", 1);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_INVALID_STATE, 0));
    CHECK(strcmp(test->fake.path, "/first") == 0);
}

static void platform_failures_carry_their_result(void)
{
    fixture *test = start();
    test->fake.begin_result = PLATFORM_FAILURE;

    response reply = begin(test, "/f", 1);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));

    test->fake.begin_result = RC3DS_PLATFORM_OK;
    test->fake.finish_result = PLATFORM_FAILURE;
    begin(test, "/f", 0);
    reply = finish(test);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(test->fake.aborts == 1);
}

static void closing_the_connection_abandons_the_write(void)
{
    fixture *test = start();

    begin(test, "/f", 4);
    rc3ds_file_service_connection_closed(&test->service);
    rc3ds_file_service_connection_closed(&test->service);

    CHECK(test->fake.aborts == 1);
}

static void reads_a_range_and_reports_the_file_size(void)
{
    fixture *test = start();
    rc3ds_file_read_request request = {.path = text("/hello.txt"), .offset = 6, .length = 100};
    rc3ds_file_read_response read = {0};
    test->fake.content = "hello world";

    response reply = call(test, &RC3DS_FILE_READ_REQUEST_LAYOUT, &request);

    CHECK(rc3ds_message_decode(&RC3DS_FILE_READ_RESPONSE_LAYOUT, reply.payload,
                               reply.header.payload_length, &read) == RC3DS_MESSAGE_OK);
    CHECK(read.file_size == 11);
    CHECK(read.data.length == 5 && memcmp(read.data.data, "world", 5) == 0);
}

static void a_read_never_exceeds_one_frame(void)
{
    fixture *test = start();
    rc3ds_file_read_request request = {.path = text("/big"), .length = UINT32_MAX};

    call(test, &RC3DS_FILE_READ_REQUEST_LAYOUT, &request);

    CHECK(test->fake.read_capacity == RC3DS_FILE_READ_MAX);
}

static void a_read_never_exceeds_the_buffer(void)
{
    fixture *test = start();
    rc3ds_file_read_request request = {.path = text("/big"), .length = UINT32_MAX};
    rc3ds_file_service_init(&test->service, &test->files, test->buffer, SMALL_BUFFER);

    call(test, &RC3DS_FILE_READ_REQUEST_LAYOUT, &request);

    CHECK(test->fake.read_capacity == SMALL_BUFFER);
}

static void lists_entries_back_to_back(void)
{
    fixture *test = start();
    static const uint8_t expected[] = {
        RC3DS_ENTRY_KIND_DIRECTORY, 0,    0,    0, 0, 3, 0, '3', 'd', 's',
        RC3DS_ENTRY_KIND_FILE,      0xD2, 0x04, 0, 0, 1, 0, 'a',
    };
    add_entry(&test->fake, RC3DS_ENTRY_KIND_DIRECTORY, 0, "3ds");
    add_entry(&test->fake, RC3DS_ENTRY_KIND_FILE, 1234, "a");

    response reply = list(test, "/", 0);
    rc3ds_directory_list_response page = listing(&reply);

    CHECK(page.complete == 1);
    CHECK(page.entries.length == sizeof expected);
    CHECK(memcmp(page.entries.data, expected, sizeof expected) == 0);
    CHECK(test->fake.opens == 1 && test->fake.closes == 1);
}

static void a_full_page_is_resumed_from_the_next_index(void)
{
    fixture *test = start();
    char name[LONG_NAME_LENGTH + 1];
    const size_t record_size = 1 + 4 + 2 + LONG_NAME_LENGTH;
    memset(name, 'n', LONG_NAME_LENGTH);
    name[LONG_NAME_LENGTH] = '\0';
    for (int i = 0; i < MAX_ENTRIES; i++)
        add_entry(&test->fake, RC3DS_ENTRY_KIND_FILE, (uint32_t)i, name);

    response reply = list(test, "/many", 0);
    rc3ds_directory_list_response first = listing(&reply);
    uint32_t first_count = (uint32_t)(first.entries.length / record_size);
    reply = list(test, "/many", first_count);
    rc3ds_directory_list_response second = listing(&reply);

    CHECK(first.complete == 0);
    CHECK(first.entries.length % record_size == 0);
    CHECK(first.entries.length + RC3DS_FRAME_HEADER_SIZE <= RC3DS_SERVER_OUTGOING_SIZE);
    CHECK(second.complete == 1);
    CHECK(first_count + second.entries.length / record_size == MAX_ENTRIES);
    CHECK(second.entries.data[1] == (uint8_t)first_count);
    CHECK(test->fake.opens == 2 && test->fake.closes == 2);
}

static void starting_past_the_end_gives_an_empty_complete_page(void)
{
    fixture *test = start();
    add_entry(&test->fake, RC3DS_ENTRY_KIND_FILE, 1, "only");

    response reply = list(test, "/", 5);
    rc3ds_directory_list_response page = listing(&reply);

    CHECK(page.complete == 1 && page.entries.length == 0);
}

static void a_directory_that_cannot_be_opened_is_not_closed(void)
{
    fixture *test = start();
    test->fake.list_result = PLATFORM_FAILURE;

    response reply = list(test, "/missing", 0);

    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
    CHECK(test->fake.closes == 0);
}

static void deletes_paths_and_creates_directories(void)
{
    fixture *test = start();
    rc3ds_path_delete_request removal = {.path = text("/old.bin")};
    rc3ds_directory_create_request creation = {.path = text("/new")};

    response reply = call(test, &RC3DS_PATH_DELETE_REQUEST_LAYOUT, &removal);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_PATH_DELETE));
    CHECK(strcmp(test->fake.path, "/old.bin") == 0);

    reply = call(test, &RC3DS_DIRECTORY_CREATE_REQUEST_LAYOUT, &creation);
    CHECK(is_empty_reply(&reply, RC3DS_TYPE_DIRECTORY_CREATE));
    CHECK(strcmp(test->fake.path, "/new") == 0);

    test->fake.change_result = PLATFORM_FAILURE;
    reply = call(test, &RC3DS_PATH_DELETE_REQUEST_LAYOUT, &removal);
    CHECK(is_error(&reply, RC3DS_ERROR_CODE_OPERATION_FAILED, PLATFORM_FAILURE));
}

int main(void)
{
    RUN(writes_a_file_sent_in_chunks);
    RUN(an_empty_file_needs_no_chunks);
    RUN(an_invalid_path_never_reaches_the_card);
    RUN(more_data_than_announced_abandons_the_write);
    RUN(finishing_short_abandons_the_write);
    RUN(one_write_at_a_time);
    RUN(platform_failures_carry_their_result);
    RUN(closing_the_connection_abandons_the_write);
    RUN(reads_a_range_and_reports_the_file_size);
    RUN(a_read_never_exceeds_one_frame);
    RUN(a_read_never_exceeds_the_buffer);
    RUN(lists_entries_back_to_back);
    RUN(a_full_page_is_resumed_from_the_next_index);
    RUN(starting_past_the_end_gives_an_empty_complete_page);
    RUN(a_directory_that_cannot_be_opened_is_not_closed);
    RUN(deletes_paths_and_creates_directories);
    return check_failures == 0 ? 0 : 1;
}
