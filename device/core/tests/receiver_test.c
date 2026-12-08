#include "check.h"
#include "rc3ds/receiver.h"

#include <stdlib.h>
#include <string.h>

enum { MAX_RECORDED_FRAMES = 8, STREAM_CAPACITY = 256 };

typedef struct {
    int count;
    rc3ds_frame_header headers[MAX_RECORDED_FRAMES];
    uint8_t first_bytes[MAX_RECORDED_FRAMES];
    uint8_t last_bytes[MAX_RECORDED_FRAMES];
} recording;

typedef struct {
    uint8_t bytes[STREAM_CAPACITY];
    size_t size;
} stream;

static void record_frame(void *context, const rc3ds_frame_header *header, const uint8_t *payload)
{
    recording *frames = context;
    if (frames->count >= MAX_RECORDED_FRAMES)
        return;
    frames->headers[frames->count] = *header;
    if (header->payload_length > 0) {
        frames->first_bytes[frames->count] = payload[0];
        frames->last_bytes[frames->count] = payload[header->payload_length - 1];
    }
    frames->count++;
}

static void append_frame(stream *out, uint16_t type, uint32_t request_id, uint32_t payload_length)
{
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_REQUEST,
        .type = type,
        .request_id = request_id,
        .payload_length = payload_length,
    };
    rc3ds_frame_header_encode(&header, out->bytes + out->size);
    out->size += RC3DS_FRAME_HEADER_SIZE;
    for (uint32_t i = 0; i < payload_length; i++)
        out->bytes[out->size++] = (uint8_t)(type + i);
}

static stream three_frames(void)
{
    stream out = {.size = 0};
    append_frame(&out, 10, 1, 5);
    append_frame(&out, 20, 2, 0);
    append_frame(&out, 30, 3, 40);
    return out;
}

static void check_three_frames(const recording *frames)
{
    CHECK(frames->count == 3);
    CHECK(frames->headers[0].type == 10 && frames->headers[0].request_id == 1);
    CHECK(frames->first_bytes[0] == 10 && frames->last_bytes[0] == 14);
    CHECK(frames->headers[1].type == 20 && frames->headers[1].payload_length == 0);
    CHECK(frames->headers[2].type == 30 && frames->headers[2].request_id == 3);
    CHECK(frames->first_bytes[2] == 30 && frames->last_bytes[2] == 69);
}

static rc3ds_receiver new_receiver(recording *frames)
{
    static uint8_t payload[RC3DS_FRAME_MAX_WIRE_PAYLOAD];
    rc3ds_receiver receiver;
    memset(frames, 0, sizeof *frames);
    rc3ds_receiver_init(&receiver, payload, record_frame, frames);
    return receiver;
}

static void delivers_frames_fed_in_one_piece(void)
{
    stream bytes = three_frames();
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);

    CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes, bytes.size) == RC3DS_FRAME_OK);

    check_three_frames(&frames);
}

static void delivers_the_same_frames_for_every_split_point(void)
{
    stream bytes = three_frames();

    for (size_t split = 0; split <= bytes.size; split++) {
        recording frames;
        rc3ds_receiver receiver = new_receiver(&frames);

        CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes, split) == RC3DS_FRAME_OK);
        CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes + split, bytes.size - split) ==
              RC3DS_FRAME_OK);

        check_three_frames(&frames);
    }
}

static void delivers_frames_fed_one_byte_at_a_time(void)
{
    stream bytes = three_frames();
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);

    for (size_t i = 0; i < bytes.size; i++)
        CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes + i, 1) == RC3DS_FRAME_OK);

    check_three_frames(&frames);
}

static void holds_back_an_incomplete_frame(void)
{
    stream bytes = three_frames();
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);

    CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes, bytes.size - 1) == RC3DS_FRAME_OK);

    CHECK(frames.count == 2);
}

static void accepts_a_payload_of_the_maximum_size(void)
{
    size_t size = RC3DS_FRAME_HEADER_SIZE + RC3DS_FRAME_MAX_PAYLOAD;
    uint8_t *bytes = calloc(size, 1);
    rc3ds_frame_header header = {.type = 7, .payload_length = RC3DS_FRAME_MAX_PAYLOAD};
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);
    rc3ds_frame_header_encode(&header, bytes);
    bytes[size - 1] = 0x5A;

    CHECK(rc3ds_receiver_feed(&receiver, bytes, size) == RC3DS_FRAME_OK);

    CHECK(frames.count == 1);
    CHECK(frames.headers[0].payload_length == RC3DS_FRAME_MAX_PAYLOAD);
    CHECK(frames.last_bytes[0] == 0x5A);
    free(bytes);
}

static void stops_at_an_invalid_header_and_stays_stopped(void)
{
    stream bytes = three_frames();
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);
    size_t second_header = RC3DS_FRAME_HEADER_SIZE + 5;
    bytes.bytes[second_header] = 'X';

    CHECK(rc3ds_receiver_feed(&receiver, bytes.bytes, bytes.size) == RC3DS_FRAME_BAD_MAGIC);
    CHECK(frames.count == 1);

    stream valid = three_frames();
    CHECK(rc3ds_receiver_feed(&receiver, valid.bytes, valid.size) == RC3DS_FRAME_BAD_MAGIC);
    CHECK(frames.count == 1);
}

static void rejects_an_oversized_frame_before_reading_its_payload(void)
{
    uint8_t bytes[RC3DS_FRAME_HEADER_SIZE] = {'R', 'C', '3', 'D', RC3DS_PROTOCOL_VERSION};
    recording frames;
    rc3ds_receiver receiver = new_receiver(&frames);
    bytes[12] = 0x11;
    bytes[14] = 0x01;

    CHECK(rc3ds_receiver_feed(&receiver, bytes, sizeof bytes) == RC3DS_FRAME_PAYLOAD_TOO_LARGE);
    CHECK(frames.count == 0);
}

int main(void)
{
    RUN(delivers_frames_fed_in_one_piece);
    RUN(delivers_the_same_frames_for_every_split_point);
    RUN(delivers_frames_fed_one_byte_at_a_time);
    RUN(holds_back_an_incomplete_frame);
    RUN(accepts_a_payload_of_the_maximum_size);
    RUN(stops_at_an_invalid_header_and_stays_stopped);
    RUN(rejects_an_oversized_frame_before_reading_its_payload);
    return check_failures == 0 ? 0 : 1;
}
