#include "rc3ds/discovery.h"

#include <stdlib.h>
#include <string.h>

#define NAME "fuzz"

enum { REQUEST_ID_OFFSET = 8 };

static uint8_t reply[RC3DS_DISCOVERY_DATAGRAM_SIZE];

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static const rc3ds_discover_response card = {
        .role = RC3DS_ROLE_AGENT,
        .build = 1,
        .title_id = 0x000400000F3D5A00,
        .port = RC3DS_DEFAULT_PORT,
        .name = {(const uint8_t *)NAME, sizeof NAME - 1},
    };
    size_t length = rc3ds_discovery_answer(&card, data, size, reply);
    rc3ds_frame_header header;

    if (length == 0)
        return 0;
    if (size != RC3DS_FRAME_HEADER_SIZE || length > sizeof reply ||
        rc3ds_frame_header_decode(reply, &header) != RC3DS_FRAME_OK ||
        header.kind != RC3DS_FRAME_RESPONSE ||
        header.payload_length != length - RC3DS_FRAME_HEADER_SIZE ||
        memcmp(reply + REQUEST_ID_OFFSET, data + REQUEST_ID_OFFSET, 4) != 0)
        abort();
    return 0;
}
