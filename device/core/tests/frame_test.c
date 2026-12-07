#include "check.h"
#include "rc3ds/frame.h"

#include <string.h>

static const uint8_t GOLDEN_RESPONSE[RC3DS_FRAME_HEADER_SIZE] = {
    'R', 'C', '3', 'D', 0x01, 0x05, 0x34, 0x12, 0xEF, 0xBE, 0xAD, 0xDE, 0x00, 0x00, 0x01, 0x00,
};

static rc3ds_frame_header golden_response_header(void)
{
    return (rc3ds_frame_header){
        .kind = RC3DS_FRAME_RESPONSE,
        .more_follows = true,
        .type = 0x1234,
        .request_id = 0xDEADBEEF,
        .payload_length = RC3DS_FRAME_MAX_PAYLOAD,
    };
}

static rc3ds_frame_status decode_golden_with(int offset, uint8_t value, rc3ds_frame_header *header)
{
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE];
    memcpy(bytes, GOLDEN_RESPONSE, sizeof bytes);
    bytes[offset] = value;
    return rc3ds_frame_header_decode(bytes, header);
}

static void encodes_the_golden_bytes(void)
{
    rc3ds_frame_header header = golden_response_header();
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE];

    rc3ds_frame_header_encode(&header, bytes);

    CHECK(memcmp(bytes, GOLDEN_RESPONSE, sizeof bytes) == 0);
}

static void decodes_the_golden_bytes(void)
{
    rc3ds_frame_header expected = golden_response_header();
    rc3ds_frame_header header = {0};

    CHECK(rc3ds_frame_header_decode(GOLDEN_RESPONSE, &header) == RC3DS_FRAME_OK);

    CHECK(header.kind == expected.kind);
    CHECK(header.more_follows == expected.more_follows);
    CHECK(header.type == expected.type);
    CHECK(header.request_id == expected.request_id);
    CHECK(header.payload_length == expected.payload_length);
}

static void round_trips_every_kind(void)
{
    for (int kind = RC3DS_FRAME_REQUEST; kind <= RC3DS_FRAME_EVENT; kind++) {
        rc3ds_frame_header sent = {.kind = (rc3ds_frame_kind)kind, .type = 7, .request_id = 42};
        rc3ds_frame_header received = {0};
        uint8_t bytes[RC3DS_FRAME_HEADER_SIZE];

        rc3ds_frame_header_encode(&sent, bytes);

        CHECK(rc3ds_frame_header_decode(bytes, &received) == RC3DS_FRAME_OK);
        CHECK(received.kind == sent.kind);
        CHECK(received.type == sent.type);
        CHECK(received.request_id == sent.request_id);
        CHECK(!received.more_follows);
        CHECK(received.payload_length == 0);
    }
}

static void rejects_a_wrong_magic(void)
{
    rc3ds_frame_header header;
    CHECK(decode_golden_with(0, 'X', &header) == RC3DS_FRAME_BAD_MAGIC);
    CHECK(decode_golden_with(3, 'd', &header) == RC3DS_FRAME_BAD_MAGIC);
}

static void rejects_an_unknown_version(void)
{
    rc3ds_frame_header header;
    CHECK(decode_golden_with(4, 0, &header) == RC3DS_FRAME_UNSUPPORTED_VERSION);
    CHECK(decode_golden_with(4, RC3DS_PROTOCOL_VERSION + 1, &header) ==
          RC3DS_FRAME_UNSUPPORTED_VERSION);
}

static void rejects_reserved_flags_and_unknown_kinds(void)
{
    rc3ds_frame_header header;
    CHECK(decode_golden_with(5, 0x08, &header) == RC3DS_FRAME_BAD_FLAGS);
    CHECK(decode_golden_with(5, 0x80, &header) == RC3DS_FRAME_BAD_FLAGS);
    CHECK(decode_golden_with(5, 0x03, &header) == RC3DS_FRAME_BAD_FLAGS);
}

static void rejects_a_payload_over_the_limit(void)
{
    rc3ds_frame_header header;
    CHECK(decode_golden_with(12, 0x10, &header) == RC3DS_FRAME_OK);
    CHECK(header.payload_length == RC3DS_FRAME_MAX_WIRE_PAYLOAD);
    CHECK(decode_golden_with(12, 0x11, &header) == RC3DS_FRAME_PAYLOAD_TOO_LARGE);
    CHECK(decode_golden_with(15, 0xFF, &header) == RC3DS_FRAME_PAYLOAD_TOO_LARGE);
}

int main(void)
{
    RUN(encodes_the_golden_bytes);
    RUN(decodes_the_golden_bytes);
    RUN(round_trips_every_kind);
    RUN(rejects_a_wrong_magic);
    RUN(rejects_an_unknown_version);
    RUN(rejects_reserved_flags_and_unknown_kinds);
    RUN(rejects_a_payload_over_the_limit);
    return check_failures == 0 ? 0 : 1;
}
