#include "rc3ds/discovery.h"

static bool is_discover_request(const uint8_t *datagram, size_t length, rc3ds_frame_header *request)
{
    return length == RC3DS_FRAME_HEADER_SIZE &&
           rc3ds_frame_header_decode(datagram, request) == RC3DS_FRAME_OK &&
           request->kind == RC3DS_FRAME_REQUEST && !request->more_follows &&
           request->type == RC3DS_TYPE_DISCOVER && request->payload_length == 0;
}

size_t rc3ds_discovery_answer(const rc3ds_discover_response *card, const uint8_t *datagram,
                              size_t length, uint8_t reply[RC3DS_DISCOVERY_REPLY_SIZE])
{
    rc3ds_frame_header request;
    size_t payload_length = 0;

    if (!is_discover_request(datagram, length, &request))
        return 0;
    if (rc3ds_message_encode(&RC3DS_DISCOVER_RESPONSE_LAYOUT, card, reply + RC3DS_FRAME_HEADER_SIZE,
                             RC3DS_DISCOVERY_REPLY_SIZE - RC3DS_FRAME_HEADER_SIZE,
                             &payload_length) != RC3DS_MESSAGE_OK)
        return 0;

    rc3ds_frame_header response = {
        .kind = RC3DS_FRAME_RESPONSE,
        .type = RC3DS_TYPE_DISCOVER,
        .request_id = request.request_id,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&response, reply);
    return RC3DS_FRAME_HEADER_SIZE + payload_length;
}
