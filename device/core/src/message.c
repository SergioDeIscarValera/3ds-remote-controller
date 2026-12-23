#include "rc3ds/message.h"

#include <stdbool.h>
#include <string.h>

typedef struct {
    uint8_t *cursor;
    size_t remaining;
} writer;

typedef struct {
    const uint8_t *cursor;
    size_t remaining;
} reader;

static size_t scalar_size(rc3ds_field_type type)
{
    switch (type) {
    case RC3DS_FIELD_U8:
        return 1;
    case RC3DS_FIELD_U16:
        return 2;
    case RC3DS_FIELD_U32:
    case RC3DS_FIELD_I32:
        return 4;
    case RC3DS_FIELD_U64:
        return 8;
    default:
        return 0;
    }
}

_Static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
               "a scalar is the same bytes in memory and on the wire");

/* Of a size that the compiler knows, a copy is one instruction and not a call. */
static void copy_scalar(void *to, const void *from, size_t size)
{
    switch (size) {
    case 1:
        memcpy(to, from, 1);
        break;
    case 2:
        memcpy(to, from, 2);
        break;
    case 4:
        memcpy(to, from, 4);
        break;
    default:
        memcpy(to, from, 8);
        break;
    }
}

static bool write_scalar(writer *out, const void *field, size_t size)
{
    if (out->remaining < size)
        return false;
    copy_scalar(out->cursor, field, size);
    out->cursor += size;
    out->remaining -= size;
    return true;
}

static bool write_bytes(writer *out, const uint8_t *data, size_t size)
{
    if (out->remaining < size)
        return false;
    if (size > 0)
        memcpy(out->cursor, data, size);
    out->cursor += size;
    out->remaining -= size;
    return true;
}

static bool read_scalar(reader *in, void *field, size_t size)
{
    if (in->remaining < size)
        return false;
    copy_scalar(field, in->cursor, size);
    in->cursor += size;
    in->remaining -= size;
    return true;
}

static void read_span(reader *in, rc3ds_span *span, size_t size)
{
    span->data = in->cursor;
    span->length = (uint32_t)size;
    in->cursor += size;
    in->remaining -= size;
}

static rc3ds_message_status encode_field(writer *out, rc3ds_field_type type, const void *field)
{
    rc3ds_span span;
    uint16_t length;

    switch (type) {
    case RC3DS_FIELD_TEXT:
    case RC3DS_FIELD_BYTES:
        memcpy(&span, field, sizeof span);
        if (span.length > RC3DS_TEXT_MAX_LENGTH)
            return RC3DS_MESSAGE_TEXT_TOO_LONG;
        length = (uint16_t)span.length;
        if (!write_scalar(out, &length, sizeof length) || !write_bytes(out, span.data, span.length))
            return RC3DS_MESSAGE_NO_SPACE;
        return RC3DS_MESSAGE_OK;
    case RC3DS_FIELD_REST:
        memcpy(&span, field, sizeof span);
        return write_bytes(out, span.data, span.length) ? RC3DS_MESSAGE_OK : RC3DS_MESSAGE_NO_SPACE;
    default:
        return write_scalar(out, field, scalar_size(type)) ? RC3DS_MESSAGE_OK
                                                           : RC3DS_MESSAGE_NO_SPACE;
    }
}

static rc3ds_message_status decode_field(reader *in, rc3ds_field_type type, void *field)
{
    rc3ds_span span;
    uint16_t length;

    switch (type) {
    case RC3DS_FIELD_TEXT:
    case RC3DS_FIELD_BYTES:
        if (!read_scalar(in, &length, sizeof length))
            return RC3DS_MESSAGE_TRUNCATED;
        if (length > RC3DS_TEXT_MAX_LENGTH)
            return RC3DS_MESSAGE_TEXT_TOO_LONG;
        if (in->remaining < length)
            return RC3DS_MESSAGE_TRUNCATED;
        read_span(in, &span, length);
        memcpy(field, &span, sizeof span);
        return RC3DS_MESSAGE_OK;
    case RC3DS_FIELD_REST:
        read_span(in, &span, in->remaining);
        memcpy(field, &span, sizeof span);
        return RC3DS_MESSAGE_OK;
    default:
        return read_scalar(in, field, scalar_size(type)) ? RC3DS_MESSAGE_OK
                                                         : RC3DS_MESSAGE_TRUNCATED;
    }
}

rc3ds_message_status rc3ds_message_encode(const rc3ds_layout *layout, const void *message,
                                          uint8_t *out, size_t capacity, size_t *written)
{
    writer destination = {out, capacity};

    for (uint16_t i = 0; i < layout->field_count; i++) {
        const rc3ds_field *field = &layout->fields[i];
        rc3ds_message_status status =
            encode_field(&destination, field->type, (const uint8_t *)message + field->offset);
        if (status != RC3DS_MESSAGE_OK)
            return status;
    }
    *written = capacity - destination.remaining;
    return RC3DS_MESSAGE_OK;
}

rc3ds_message_status rc3ds_message_decode(const rc3ds_layout *layout, const uint8_t *payload,
                                          size_t length, void *message)
{
    reader source = {payload, length};

    for (uint16_t i = 0; i < layout->field_count; i++) {
        const rc3ds_field *field = &layout->fields[i];
        rc3ds_message_status status =
            decode_field(&source, field->type, (uint8_t *)message + field->offset);
        if (status != RC3DS_MESSAGE_OK)
            return status;
    }
    return source.remaining == 0 ? RC3DS_MESSAGE_OK : RC3DS_MESSAGE_TRAILING_BYTES;
}
