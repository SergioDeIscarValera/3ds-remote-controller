#include "rc3ds/receiver.h"

#include <stdbool.h>
#include <string.h>

typedef struct {
    const uint8_t *cursor;
    size_t remaining;
} input;

static size_t move_bytes(input *source, uint8_t *destination, size_t wanted)
{
    size_t moved = source->remaining < wanted ? source->remaining : wanted;
    if (moved > 0)
        memcpy(destination, source->cursor, moved);
    source->cursor += moved;
    source->remaining -= moved;
    return moved;
}

static bool header_is_complete(const rc3ds_receiver *receiver)
{
    return receiver->header_filled == RC3DS_FRAME_HEADER_SIZE;
}

static void fill_header(rc3ds_receiver *receiver, input *source)
{
    receiver->header_filled += move_bytes(source, receiver->header_bytes + receiver->header_filled,
                                          RC3DS_FRAME_HEADER_SIZE - receiver->header_filled);
    if (header_is_complete(receiver))
        receiver->failure = rc3ds_frame_header_decode(receiver->header_bytes, &receiver->header);
}

static void fill_payload(rc3ds_receiver *receiver, input *source)
{
    receiver->payload_filled +=
        move_bytes(source, receiver->payload + receiver->payload_filled,
                   receiver->header.payload_length - receiver->payload_filled);
}

static void deliver_if_complete(rc3ds_receiver *receiver)
{
    if (receiver->payload_filled < receiver->header.payload_length)
        return;
    receiver->on_frame(receiver->context, &receiver->header, receiver->payload);
    receiver->header_filled = 0;
    receiver->payload_filled = 0;
}

void rc3ds_receiver_init(rc3ds_receiver *receiver, uint8_t *payload_buffer,
                         rc3ds_frame_callback on_frame, void *context)
{
    memset(receiver, 0, sizeof *receiver);
    receiver->on_frame = on_frame;
    receiver->context = context;
    receiver->payload = payload_buffer;
    receiver->failure = RC3DS_FRAME_OK;
}

rc3ds_frame_status rc3ds_receiver_feed(rc3ds_receiver *receiver, const uint8_t *data, size_t size)
{
    input source = {data, size};

    while (receiver->failure == RC3DS_FRAME_OK && source.remaining > 0) {
        if (!header_is_complete(receiver)) {
            fill_header(receiver, &source);
            if (!header_is_complete(receiver) || receiver->failure != RC3DS_FRAME_OK)
                continue;
        } else {
            fill_payload(receiver, &source);
        }
        deliver_if_complete(receiver);
    }
    return receiver->failure;
}
