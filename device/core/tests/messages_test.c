#include "check.h"
#include "rc3ds/messages.h"

#include <string.h>

static const uint8_t GOLDEN_HELLO_RESPONSE[] = {
    RC3DS_ROLE_PROBE, /* role */
    0x2A,
    0x00,
    0x00,
    0x00, /* build */
    0x00,
    0x50,
    0x3D,
    0x0F,
    0x00,
    0x00,
    0x04,
    0x00, /* title_id */
    0x05,
    0x00,
    0x00,
    0x00, /* features */
    0x02,
    0x00,
    0xAD,
    0x6E, /* console_id */
};

static void hello_response_matches_the_golden_bytes(void)
{
    rc3ds_hello_response response = {
        .role = RC3DS_ROLE_PROBE,
        .build = 42,
        .title_id = 0x000400000F3D5000,
        .features = 5,
        .console_id = {(const uint8_t *)"\xad\x6e", 2},
    };
    uint8_t bytes[sizeof GOLDEN_HELLO_RESPONSE];
    size_t written = 0;

    CHECK(rc3ds_message_encode(&RC3DS_HELLO_RESPONSE_LAYOUT, &response, bytes, sizeof bytes,
                               &written) == RC3DS_MESSAGE_OK);

    CHECK(written == sizeof GOLDEN_HELLO_RESPONSE);
    CHECK(memcmp(bytes, GOLDEN_HELLO_RESPONSE, sizeof bytes) == 0);
    CHECK(RC3DS_HELLO_RESPONSE_LAYOUT.message_type == RC3DS_TYPE_HELLO);
}

static void error_response_round_trips(void)
{
    rc3ds_error_response sent = {
        .code = RC3DS_ERROR_CODE_UNKNOWN_TYPE,
        .platform_result = 0xC8E083FC,
        .detail = {(const uint8_t *)"no such type", 12},
    };
    rc3ds_error_response received = {0};
    uint8_t bytes[32];
    size_t written = 0;

    CHECK(rc3ds_message_encode(&RC3DS_ERROR_RESPONSE_LAYOUT, &sent, bytes, sizeof bytes,
                               &written) == RC3DS_MESSAGE_OK);
    CHECK(rc3ds_message_decode(&RC3DS_ERROR_RESPONSE_LAYOUT, bytes, written, &received) ==
          RC3DS_MESSAGE_OK);

    CHECK(received.code == sent.code);
    CHECK(received.platform_result == sent.platform_result);
    CHECK(received.detail.length == sent.detail.length);
    CHECK(memcmp(received.detail.data, sent.detail.data, sent.detail.length) == 0);
}

static void directory_entries_encode_back_to_back(void)
{
    static const uint8_t golden[] = {
        RC3DS_ENTRY_KIND_DIRECTORY, 0x00, 0x00, 0x00, 0x00, 0x03, 0x00, '3', 'd', 's',
        RC3DS_ENTRY_KIND_FILE,      0xD2, 0x04, 0x00, 0x00, 0x01, 0x00, 'a',
    };
    const rc3ds_directory_entry entries[] = {
        {RC3DS_ENTRY_KIND_DIRECTORY, 0, {(const uint8_t *)"3ds", 3}},
        {RC3DS_ENTRY_KIND_FILE, 1234, {(const uint8_t *)"a", 1}},
    };
    uint8_t bytes[sizeof golden];
    size_t used = 0;

    for (size_t i = 0; i < sizeof entries / sizeof entries[0]; i++) {
        size_t written = 0;
        CHECK(rc3ds_message_encode(&RC3DS_DIRECTORY_ENTRY_LAYOUT, &entries[i], bytes + used,
                                   sizeof bytes - used, &written) == RC3DS_MESSAGE_OK);
        used += written;
    }

    CHECK(used == sizeof golden);
    CHECK(memcmp(bytes, golden, sizeof golden) == 0);
}

int main(void)
{
    RUN(hello_response_matches_the_golden_bytes);
    RUN(error_response_round_trips);
    RUN(directory_entries_encode_back_to_back);
    return check_failures == 0 ? 0 : 1;
}
