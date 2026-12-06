#include "check.h"
#include "rc3ds/discovery.h"

#include <string.h>

#define NAME "3DS XL"

static const uint8_t DISCOVER_REQUEST[] = {
    'R', 'C', '3', 'D', 0x01, 0x00, 0x03, 0x00, 0x07, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

static const uint8_t GOLDEN_REPLY[] = {
    'R',  'C',  '3',  'D',  0x01, 0x01, 0x03, 0x00, 0x07, 0x00, 0x00, 0x00, 0x17,
    0x00, 0x00, 0x00, 0x00, 0x55, 0x00, 0x00, 0x00, 0x00, 0x5A, 0x3D, 0x0F, 0x00,
    0x00, 0x04, 0x00, 0x14, 0x82, 0x06, 0x00, '3',  'D',  'S',  ' ',  'X',  'L',
};

static const rc3ds_discover_response CARD = {
    .role = RC3DS_ROLE_AGENT,
    .build = 85,
    .title_id = 0x000400000F3D5A00,
    .port = 33300,
    .name = {(const uint8_t *)NAME, sizeof NAME - 1},
};

static uint8_t reply[RC3DS_DISCOVERY_DATAGRAM_SIZE];

static size_t answer_variant(size_t byte, uint8_t value)
{
    uint8_t datagram[sizeof DISCOVER_REQUEST];
    memcpy(datagram, DISCOVER_REQUEST, sizeof datagram);
    datagram[byte] = value;
    return rc3ds_discovery_answer(&CARD, datagram, sizeof datagram, reply);
}

static void answers_a_discover_request_with_the_card(void)
{
    size_t length = rc3ds_discovery_answer(&CARD, DISCOVER_REQUEST, sizeof DISCOVER_REQUEST, reply);

    CHECK(length == sizeof GOLDEN_REPLY);
    CHECK(memcmp(reply, GOLDEN_REPLY, sizeof GOLDEN_REPLY) == 0);
}

static void ignores_datagrams_of_the_wrong_length(void)
{
    uint8_t longer[sizeof DISCOVER_REQUEST + 1] = {0};
    memcpy(longer, DISCOVER_REQUEST, sizeof DISCOVER_REQUEST);

    CHECK(rc3ds_discovery_answer(&CARD, DISCOVER_REQUEST, 0, reply) == 0);
    CHECK(rc3ds_discovery_answer(&CARD, DISCOVER_REQUEST, sizeof DISCOVER_REQUEST - 1, reply) == 0);
    CHECK(rc3ds_discovery_answer(&CARD, longer, sizeof longer, reply) == 0);
}

static void ignores_frames_that_are_not_a_discover_request(void)
{
    enum { MAGIC = 0, VERSION = 4, FLAGS = 5, TYPE = 6, PAYLOAD_LENGTH = 12 };

    CHECK(answer_variant(MAGIC, 'X') == 0);
    CHECK(answer_variant(VERSION, 2) == 0);
    CHECK(answer_variant(FLAGS, RC3DS_FRAME_RESPONSE) == 0);
    CHECK(answer_variant(FLAGS, RC3DS_FRAME_EVENT) == 0);
    CHECK(answer_variant(FLAGS, 0x04) == 0);
    CHECK(answer_variant(TYPE, RC3DS_TYPE_PING) == 0);
    CHECK(answer_variant(PAYLOAD_LENGTH, 1) == 0);
}

static void an_announcement_is_the_card_as_an_event_without_a_request_id(void)
{
    enum { FLAGS = 5, REQUEST_ID = 8, REQUEST_ID_SIZE = 4 };
    uint8_t expected[sizeof GOLDEN_REPLY];
    memcpy(expected, GOLDEN_REPLY, sizeof expected);
    expected[FLAGS] = RC3DS_FRAME_EVENT;
    memset(expected + REQUEST_ID, 0, REQUEST_ID_SIZE);

    size_t length = rc3ds_discovery_announce(&CARD, reply);

    CHECK(length == sizeof expected);
    CHECK(memcmp(reply, expected, sizeof expected) == 0);
}

static void stays_silent_when_the_name_does_not_fit(void)
{
    static const uint8_t long_name[RC3DS_TEXT_MAX_LENGTH + 1];
    rc3ds_discover_response card = CARD;
    card.name = (rc3ds_span){long_name, sizeof long_name};

    CHECK(rc3ds_discovery_answer(&card, DISCOVER_REQUEST, sizeof DISCOVER_REQUEST, reply) == 0);
    CHECK(rc3ds_discovery_announce(&card, reply) == 0);
}

static void the_longest_name_fits_the_reply_buffer(void)
{
    static const uint8_t longest_name[RC3DS_TEXT_MAX_LENGTH];
    rc3ds_discover_response card = CARD;
    card.name = (rc3ds_span){longest_name, sizeof longest_name};

    CHECK(rc3ds_discovery_answer(&card, DISCOVER_REQUEST, sizeof DISCOVER_REQUEST, reply) ==
          RC3DS_DISCOVERY_DATAGRAM_SIZE);
}

int main(void)
{
    RUN(answers_a_discover_request_with_the_card);
    RUN(ignores_datagrams_of_the_wrong_length);
    RUN(ignores_frames_that_are_not_a_discover_request);
    RUN(an_announcement_is_the_card_as_an_event_without_a_request_id);
    RUN(stays_silent_when_the_name_does_not_fit);
    RUN(the_longest_name_fits_the_reply_buffer);
    return check_failures == 0 ? 0 : 1;
}
