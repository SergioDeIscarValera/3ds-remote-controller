#include "rc3ds/message.h"

#include <stdbool.h>
#include <string.h>

enum { TEXT_LENGTH_PREFIX_SIZE = 2 };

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

static uint64_t load_scalar(const void *field, size_t size)
{
    uint8_t narrow;
    uint16_t medium;
    uint32_t wide;
    uint64_t widest;

    switch (size) {
    case 1:
        memcpy(&narrow, field, sizeof narrow);
        return narrow;
    case 2:
        memcpy(&medium, field, sizeof medium);
        return medium;
    case 4:
        memcpy(&wide, field, sizeof wide);
        return wide;
    default:
        memcpy(&widest, field, sizeof widest);
        return widest;
    }
}

static void store_scalar(void *field, size_t size, uint64_t value)
{
    uint8_t narrow = (uint8_t)value;
    uint16_t medium = (uint16_t)value;
    uint32_t wide = (uint32_t)value;

    switch (size) {
    case 1:
        memcpy(field, &narrow, sizeof narrow);
        break;
    case 2:
        memcpy(field, &medium, sizeof medium);
        break;
    case 4:
        memcpy(field, &wide, sizeof wide);
        break;
    default:
        memcpy(field, &value, sizeof value);
        break;
    }
}

static bool write_little_endian(writer *out, uint64_t value, size_t size)
{
    if (out->remaining < size)
        return false;
    for (size_t i = 0; i < size; i++)
        out->cursor[i] = (uint8_t)(value >> (8 * i));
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

static bool read_little_endian(reader *in, uint64_t *value, size_t size)
{
    if (in->remaining < size)
        return false;
    *value = 0;
    for (size_t i = 0; i < size; i++)
        *value |= (uint64_t)in->cursor[i] << (8 * i);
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

    switch (type) {
    case RC3DS_FIELD_TEXT:
    case RC3DS_FIELD_BYTES:
        memcpy(&span, field, sizeof span);
        if (span.length > RC3DS_TEXT_MAX_LENGTH)
            return RC3DS_MESSAGE_TEXT_TOO_LONG;
        if (!write_little_endian(out, span.length, TEXT_LENGTH_PREFIX_SIZE) ||
            !write_bytes(out, span.data, span.length))
            return RC3DS_MESSAGE_NO_SPACE;
        return RC3DS_MESSAGE_OK;
    case RC3DS_FIELD_REST:
        memcpy(&span, field, sizeof span);
        return write_bytes(out, span.data, span.length) ? RC3DS_MESSAGE_OK : RC3DS_MESSAGE_NO_SPACE;
    default:
        return write_little_endian(out, load_scalar(field, scalar_size(type)), scalar_size(type))
                   ? RC3DS_MESSAGE_OK
                   : RC3DS_MESSAGE_NO_SPACE;
    }
}

static rc3ds_message_status decode_field(reader *in, rc3ds_field_type type, void *field)
{
    rc3ds_span span;
    uint64_t value;

    switch (type) {
    case RC3DS_FIELD_TEXT:
    case RC3DS_FIELD_BYTES:
        if (!read_little_endian(in, &value, TEXT_LENGTH_PREFIX_SIZE))
            return RC3DS_MESSAGE_TRUNCATED;
        if (value > RC3DS_TEXT_MAX_LENGTH)
            return RC3DS_MESSAGE_TEXT_TOO_LONG;
        if (in->remaining < value)
            return RC3DS_MESSAGE_TRUNCATED;
        read_span(in, &span, (size_t)value);
        memcpy(field, &span, sizeof span);
        return RC3DS_MESSAGE_OK;
    case RC3DS_FIELD_REST:
        read_span(in, &span, in->remaining);
        memcpy(field, &span, sizeof span);
        return RC3DS_MESSAGE_OK;
    default:
        if (!read_little_endian(in, &value, scalar_size(type)))
            return RC3DS_MESSAGE_TRUNCATED;
        store_scalar(field, scalar_size(type), value);
        return RC3DS_MESSAGE_OK;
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
