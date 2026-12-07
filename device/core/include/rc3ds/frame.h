#ifndef RC3DS_FRAME_H
#define RC3DS_FRAME_H

#include <stdbool.h>
#include <stdint.h>

#define RC3DS_PROTOCOL_VERSION 1
#define RC3DS_FRAME_HEADER_SIZE 16
#ifndef RC3DS_FRAME_MAX_PAYLOAD
#define RC3DS_FRAME_MAX_PAYLOAD 65536u
#endif
/* A sealed frame carries a message of up to RC3DS_FRAME_MAX_PAYLOAD bytes and its tag. */
#define RC3DS_FRAME_TAG_SIZE 16u
#define RC3DS_FRAME_MAX_WIRE_PAYLOAD (RC3DS_FRAME_MAX_PAYLOAD + RC3DS_FRAME_TAG_SIZE)

typedef enum {
    RC3DS_FRAME_REQUEST = 0,
    RC3DS_FRAME_RESPONSE = 1,
    RC3DS_FRAME_EVENT = 2,
} rc3ds_frame_kind;

typedef struct {
    rc3ds_frame_kind kind;
    bool more_follows;
    uint16_t type;
    uint32_t request_id;
    uint32_t payload_length;
} rc3ds_frame_header;

typedef enum {
    RC3DS_FRAME_OK = 0,
    RC3DS_FRAME_BAD_MAGIC,
    RC3DS_FRAME_UNSUPPORTED_VERSION,
    RC3DS_FRAME_BAD_FLAGS,
    RC3DS_FRAME_PAYLOAD_TOO_LARGE,
} rc3ds_frame_status;

void rc3ds_frame_header_encode(const rc3ds_frame_header *header,
                               uint8_t out[RC3DS_FRAME_HEADER_SIZE]);

rc3ds_frame_status rc3ds_frame_header_decode(const uint8_t in[RC3DS_FRAME_HEADER_SIZE],
                                             rc3ds_frame_header *header);

#endif
