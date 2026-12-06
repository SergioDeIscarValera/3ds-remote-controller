#ifndef RC3DS_DISCOVERY_H
#define RC3DS_DISCOVERY_H

#include "rc3ds/frame.h"
#include "rc3ds/messages.h"

#include <stddef.h>

#define RC3DS_DISCOVERY_DATAGRAM_SIZE                                                              \
    (RC3DS_FRAME_HEADER_SIZE + 1u + 4u + 8u + 2u + 2u + RC3DS_TEXT_MAX_LENGTH)

/* Returns the length of the reply written to out, or 0 when the datagram is
   not a discover request and must be ignored. */
size_t rc3ds_discovery_answer(const rc3ds_discover_response *card, const uint8_t *datagram,
                              size_t length, uint8_t out[RC3DS_DISCOVERY_DATAGRAM_SIZE]);

/* Writes an unsolicited discover event for broadcasting; returns its length,
   or 0 when the card does not fit. Consoles in Wi-Fi power saving miss most
   broadcast queries, so announcing is what makes them reliably discoverable. */
size_t rc3ds_discovery_announce(const rc3ds_discover_response *card,
                                uint8_t out[RC3DS_DISCOVERY_DATAGRAM_SIZE]);

#endif
