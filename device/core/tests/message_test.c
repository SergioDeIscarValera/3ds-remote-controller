#include "check.h"
#include "rc3ds/message.h"

#include <stddef.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint8_t tiny;
    uint16_t small;
    uint32_t medium;
    uint64_t large;
    int32_t negative;
    rc3ds_span name;
} fixed_sample;

typedef struct {
    uint16_t sequence;
    rc3ds_span rest;
} stream_sample;

typedef struct {
    rc3ds_span key;
} keyed_sample;

static const rc3ds_field FIXED_FIELDS[] = {
    {RC3DS_FIELD_U8, offsetof(fixed_sample, tiny)},
    {RC3DS_FIELD_U16, offsetof(fixed_sample, small)},
    {RC3DS_FIELD_U32, offsetof(fixed_sample, medium)},
    {RC3DS_FIELD_U64, offsetof(fixed_sample, large)},
    {RC3DS_FIELD_I32, offsetof(fixed_sample, negative)},
    {RC3DS_FIELD_TEXT, offsetof(fixed_sample, name)},
};
static const rc3ds_layout FIXED_LAYOUT = {1, 6, FIXED_FIELDS};

static const rc3ds_field STREAM_FIELDS[] = {
    {RC3DS_FIELD_U16, offsetof(stream_sample, sequence)},
    {RC3DS_FIELD_REST, offsetof(stream_sample, rest)},
};
static const rc3ds_layout STREAM_LAYOUT = {2, 2, STREAM_FIELDS};

static const rc3ds_field KEYED_FIELDS[] = {{RC3DS_FIELD_BYTES, offsetof(keyed_sample, key)}};
static const rc3ds_layout KEYED_LAYOUT = {3, 1, KEYED_FIELDS};

static const uint8_t GOLDEN_FIXED[] = {
    0xAB,                                           /* tiny */
    0x34, 0x12,                                     /* small */
    0xEF, 0xBE, 0xAD, 0xDE,                         /* medium */
    0x08, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01, /* large */
    0xFE, 0xFF, 0xFF, 0xFF,                         /* negative = -2 */
    0x03, 0x00, '3',  'D',  'S',                    /* name */
};

static fixed_sample golden_fixed_sample(void)
{
    return (fixed_sample){
        .tiny = 0xAB,
        .small = 0x1234,
        .medium = 0xDEADBEEF,
        .large = 0x0102030405060708,
        .negative = -2,
        .name = {(const uint8_t *)"3DS", 3},
    };
}

static uint8_t *exact_copy(const uint8_t *bytes, size_t size)
{
    uint8_t *copy = malloc(size == 0 ? 1 : size);
    memcpy(copy, bytes, size);
    return copy;
}

static void encodes_the_golden_bytes(void)
{
    fixed_sample sample = golden_fixed_sample();
    uint8_t bytes[sizeof GOLDEN_FIXED];
    size_t written = 0;

    CHECK(rc3ds_message_encode(&FIXED_LAYOUT, &sample, bytes, sizeof bytes, &written) ==
          RC3DS_MESSAGE_OK);

    CHECK(written == sizeof GOLDEN_FIXED);
    CHECK(memcmp(bytes, GOLDEN_FIXED, sizeof GOLDEN_FIXED) == 0);
}

static void decodes_the_golden_bytes(void)
{
    fixed_sample expected = golden_fixed_sample();
    fixed_sample sample = {0};

    CHECK(rc3ds_message_decode(&FIXED_LAYOUT, GOLDEN_FIXED, sizeof GOLDEN_FIXED, &sample) ==
          RC3DS_MESSAGE_OK);

    CHECK(sample.tiny == expected.tiny);
    CHECK(sample.small == expected.small);
    CHECK(sample.medium == expected.medium);
    CHECK(sample.large == expected.large);
    CHECK(sample.negative == expected.negative);
    CHECK(sample.name.length == 3);
    CHECK(sample.name.data == GOLDEN_FIXED + sizeof GOLDEN_FIXED - 3);
}

static void refuses_to_encode_into_any_smaller_buffer(void)
{
    fixed_sample sample = golden_fixed_sample();

    for (size_t capacity = 0; capacity < sizeof GOLDEN_FIXED; capacity++) {
        uint8_t *bytes = malloc(capacity == 0 ? 1 : capacity);
        size_t written = 0;
        CHECK(rc3ds_message_encode(&FIXED_LAYOUT, &sample, bytes, capacity, &written) ==
              RC3DS_MESSAGE_NO_SPACE);
        free(bytes);
    }
}

static void reports_every_truncated_payload(void)
{
    for (size_t length = 0; length < sizeof GOLDEN_FIXED; length++) {
        uint8_t *payload = exact_copy(GOLDEN_FIXED, length);
        fixed_sample sample;
        CHECK(rc3ds_message_decode(&FIXED_LAYOUT, payload, length, &sample) ==
              RC3DS_MESSAGE_TRUNCATED);
        free(payload);
    }
}

static void reports_trailing_bytes(void)
{
    uint8_t payload[sizeof GOLDEN_FIXED + 1] = {0};
    fixed_sample sample;
    memcpy(payload, GOLDEN_FIXED, sizeof GOLDEN_FIXED);

    CHECK(rc3ds_message_decode(&FIXED_LAYOUT, payload, sizeof payload, &sample) ==
          RC3DS_MESSAGE_TRAILING_BYTES);
}

static void limits_text_length_in_both_directions(void)
{
    static uint8_t long_text[RC3DS_TEXT_MAX_LENGTH + 1];
    fixed_sample sample = golden_fixed_sample();
    uint8_t bytes[sizeof GOLDEN_FIXED + sizeof long_text];
    size_t written = 0;

    sample.name = (rc3ds_span){long_text, RC3DS_TEXT_MAX_LENGTH};
    CHECK(rc3ds_message_encode(&FIXED_LAYOUT, &sample, bytes, sizeof bytes, &written) ==
          RC3DS_MESSAGE_OK);

    sample.name.length = RC3DS_TEXT_MAX_LENGTH + 1;
    CHECK(rc3ds_message_encode(&FIXED_LAYOUT, &sample, bytes, sizeof bytes, &written) ==
          RC3DS_MESSAGE_TEXT_TOO_LONG);

    memcpy(bytes, GOLDEN_FIXED, sizeof GOLDEN_FIXED);
    bytes[sizeof GOLDEN_FIXED - 5] = 0x01;
    bytes[sizeof GOLDEN_FIXED - 4] = 0x04;
    CHECK(rc3ds_message_decode(&FIXED_LAYOUT, bytes, sizeof bytes, &sample) ==
          RC3DS_MESSAGE_TEXT_TOO_LONG);
}

static void rest_takes_whatever_follows(void)
{
    const uint8_t payload[] = {0x02, 0x01, 0xAA, 0xBB, 0xCC};
    stream_sample sample = {0};
    uint8_t bytes[sizeof payload];
    size_t written = 0;

    CHECK(rc3ds_message_decode(&STREAM_LAYOUT, payload, sizeof payload, &sample) ==
          RC3DS_MESSAGE_OK);
    CHECK(sample.sequence == 0x0102);
    CHECK(sample.rest.length == 3);
    CHECK(sample.rest.data == payload + 2);

    CHECK(rc3ds_message_encode(&STREAM_LAYOUT, &sample, bytes, sizeof bytes, &written) ==
          RC3DS_MESSAGE_OK);
    CHECK(written == sizeof payload);
    CHECK(memcmp(bytes, payload, sizeof payload) == 0);
}

static void rest_may_be_empty(void)
{
    const uint8_t payload[] = {0x07, 0x00};
    stream_sample sample = {.rest = {payload, 99}};

    CHECK(rc3ds_message_decode(&STREAM_LAYOUT, payload, sizeof payload, &sample) ==
          RC3DS_MESSAGE_OK);
    CHECK(sample.sequence == 7);
    CHECK(sample.rest.length == 0);
}

static void bytes_carry_any_value_with_a_length(void)
{
    const uint8_t payload[] = {0x03, 0x00, 0xFF, 0x00, 0xFE};
    keyed_sample sample = {0};
    uint8_t bytes[sizeof payload];
    size_t written = 0;

    CHECK(rc3ds_message_decode(&KEYED_LAYOUT, payload, sizeof payload, &sample) ==
          RC3DS_MESSAGE_OK);
    CHECK(sample.key.length == 3);
    CHECK(sample.key.data == payload + 2);
    CHECK(rc3ds_message_encode(&KEYED_LAYOUT, &sample, bytes, sizeof bytes, &written) ==
          RC3DS_MESSAGE_OK);
    CHECK(written == sizeof payload);
    CHECK(memcmp(bytes, payload, sizeof payload) == 0);

    CHECK(rc3ds_message_decode(&KEYED_LAYOUT, payload, sizeof payload - 1, &sample) ==
          RC3DS_MESSAGE_TRUNCATED);
}

static void limits_bytes_length_in_both_directions(void)
{
    static uint8_t long_key[2 + RC3DS_TEXT_MAX_LENGTH + 1];
    keyed_sample sample = {{long_key, RC3DS_TEXT_MAX_LENGTH + 1}};
    size_t written = 0;

    CHECK(rc3ds_message_encode(&KEYED_LAYOUT, &sample, long_key, sizeof long_key, &written) ==
          RC3DS_MESSAGE_TEXT_TOO_LONG);

    long_key[0] = 0x01;
    long_key[1] = 0x04;
    CHECK(rc3ds_message_decode(&KEYED_LAYOUT, long_key, sizeof long_key, &sample) ==
          RC3DS_MESSAGE_TEXT_TOO_LONG);
}

int main(void)
{
    RUN(encodes_the_golden_bytes);
    RUN(decodes_the_golden_bytes);
    RUN(refuses_to_encode_into_any_smaller_buffer);
    RUN(reports_every_truncated_payload);
    RUN(reports_trailing_bytes);
    RUN(limits_text_length_in_both_directions);
    RUN(rest_takes_whatever_follows);
    RUN(bytes_carry_any_value_with_a_length);
    RUN(limits_bytes_length_in_both_directions);
    RUN(rest_may_be_empty);
    return check_failures == 0 ? 0 : 1;
}
