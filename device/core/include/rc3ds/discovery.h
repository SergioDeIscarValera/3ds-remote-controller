#ifndef RC3DS_DISCOVERY_H
#define RC3DS_DISCOVERY_H

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

#include <stddef.h>

#define RC3DS_DISCOVERY_REPLY_SIZE                                                                 \
    (RC3DS_FRAME_HEADER_SIZE + 1u + 4u + 8u + 2u + 2u + RC3DS_TEXT_MAX_LENGTH)

/* Returns the length of the reply written to reply, or 0 when the datagram is
   not a discover request and must be ignored. */
size_t rc3ds_discovery_answer(const rc3ds_discover_response *card, const uint8_t *datagram,
                              size_t length, uint8_t reply[RC3DS_DISCOVERY_REPLY_SIZE]);

#endif
