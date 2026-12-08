#ifndef RC3DS_RECEIVER_H
#define RC3DS_RECEIVER_H

#include "rc3ds/frame.h"

#include <stddef.h>

typedef void (*rc3ds_frame_callback)(void *context, const rc3ds_frame_header *header,
                                     const uint8_t *payload);

typedef struct {
    rc3ds_frame_callback on_frame;
    void *context;
    uint8_t *payload;
    uint8_t header_bytes[RC3DS_FRAME_HEADER_SIZE];
    size_t header_filled;
    size_t payload_filled;
    rc3ds_frame_header header;
    rc3ds_frame_status failure;
} rc3ds_receiver;

/* payload_buffer must hold RC3DS_FRAME_MAX_WIRE_PAYLOAD bytes and outlive the receiver. */
void rc3ds_receiver_init(rc3ds_receiver *receiver, uint8_t *payload_buffer,
                         rc3ds_frame_callback on_frame, void *context);

/* Once a status other than RC3DS_FRAME_OK is returned the stream is unusable:
   every later call returns the same status and consumes nothing. */
rc3ds_frame_status rc3ds_receiver_feed(rc3ds_receiver *receiver, const uint8_t *data, size_t size);

#endif
