#include "rc3ds/frame.h"

enum {
    MAGIC_OFFSET = 0,
    VERSION_OFFSET = 4,
    FLAGS_OFFSET = 5,
    TYPE_OFFSET = 6,
    REQUEST_ID_OFFSET = 8,
    PAYLOAD_LENGTH_OFFSET = 12,
};

enum {
    KIND_MASK = 0x03,
    MORE_FOLLOWS_FLAG = 0x04,
    KNOWN_FLAGS = KIND_MASK | MORE_FOLLOWS_FLAG,
};

static const uint8_t MAGIC[4] = {'R', 'C', '3', 'D'};

static void write_u16(uint8_t *out, uint16_t value)
{
    out[0] = (uint8_t)(value & 0xFF);
    out[1] = (uint8_t)(value >> 8);
}

static void write_u32(uint8_t *out, uint32_t value)
{
    write_u16(out, (uint16_t)(value & 0xFFFF));
    write_u16(out + 2, (uint16_t)(value >> 16));
}

static uint16_t read_u16(const uint8_t *in)
{
    return (uint16_t)(in[0] | (in[1] << 8));
}

static uint32_t read_u32(const uint8_t *in)
{
    return (uint32_t)read_u16(in) | ((uint32_t)read_u16(in + 2) << 16);
}

static bool has_magic(const uint8_t *in)
{
    for (int i = 0; i < 4; i++) {
        if (in[MAGIC_OFFSET + i] != MAGIC[i])
            return false;
    }
    return true;
}

void rc3ds_frame_header_encode(const rc3ds_frame_header *header,
                               uint8_t out[RC3DS_FRAME_HEADER_SIZE])
{
    for (int i = 0; i < 4; i++)
        out[MAGIC_OFFSET + i] = MAGIC[i];
    out[VERSION_OFFSET] = RC3DS_PROTOCOL_VERSION;
    out[FLAGS_OFFSET] =
        (uint8_t)((unsigned)header->kind | (header->more_follows ? MORE_FOLLOWS_FLAG : 0u));
    write_u16(out + TYPE_OFFSET, header->type);
    write_u32(out + REQUEST_ID_OFFSET, header->request_id);
    write_u32(out + PAYLOAD_LENGTH_OFFSET, header->payload_length);
}

rc3ds_frame_status rc3ds_frame_header_decode(const uint8_t in[RC3DS_FRAME_HEADER_SIZE],
                                             rc3ds_frame_header *header)
{
    if (!has_magic(in))
        return RC3DS_FRAME_BAD_MAGIC;
    if (in[VERSION_OFFSET] != RC3DS_PROTOCOL_VERSION)
        return RC3DS_FRAME_UNSUPPORTED_VERSION;

    uint8_t flags = in[FLAGS_OFFSET];
    uint8_t kind = flags & KIND_MASK;
    if ((flags & ~KNOWN_FLAGS) != 0 || kind > RC3DS_FRAME_EVENT)
        return RC3DS_FRAME_BAD_FLAGS;

    uint32_t payload_length = read_u32(in + PAYLOAD_LENGTH_OFFSET);
    if (payload_length > RC3DS_FRAME_MAX_WIRE_PAYLOAD)
        return RC3DS_FRAME_PAYLOAD_TOO_LARGE;

    header->kind = (rc3ds_frame_kind)kind;
    header->more_follows = (flags & MORE_FOLLOWS_FLAG) != 0;
    header->type = read_u16(in + TYPE_OFFSET);
    header->request_id = read_u32(in + REQUEST_ID_OFFSET);
    header->payload_length = payload_length;
    return RC3DS_FRAME_OK;
}
