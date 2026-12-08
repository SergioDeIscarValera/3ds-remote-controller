#ifndef RC3DS_MESSAGE_H
#define RC3DS_MESSAGE_H

#include <stddef.h>
#include <stdint.h>

#define RC3DS_TEXT_MAX_LENGTH 1024u

typedef enum {
    RC3DS_FIELD_U8,
    RC3DS_FIELD_U16,
    RC3DS_FIELD_U32,
    RC3DS_FIELD_U64,
    RC3DS_FIELD_I32,
    RC3DS_FIELD_TEXT,
    RC3DS_FIELD_BYTES,
    RC3DS_FIELD_REST,
} rc3ds_field_type;

typedef struct {
    const uint8_t *data;
    uint32_t length;
} rc3ds_span;

typedef struct {
    rc3ds_field_type type;
    uint16_t offset;
} rc3ds_field;

typedef struct {
    uint16_t message_type;
    uint16_t field_count;
    const rc3ds_field *fields;
} rc3ds_layout;

typedef enum {
    RC3DS_MESSAGE_OK = 0,
    RC3DS_MESSAGE_TRUNCATED,
    RC3DS_MESSAGE_TRAILING_BYTES,
    RC3DS_MESSAGE_NO_SPACE,
    RC3DS_MESSAGE_TEXT_TOO_LONG,
} rc3ds_message_status;

rc3ds_message_status rc3ds_message_encode(const rc3ds_layout *layout, const void *message,
                                          uint8_t *out, size_t capacity, size_t *written);

rc3ds_message_status rc3ds_message_decode(const rc3ds_layout *layout, const uint8_t *payload,
                                          size_t length, void *message);

#endif
