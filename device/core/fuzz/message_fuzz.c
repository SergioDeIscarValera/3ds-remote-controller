#include "rc3ds/messages.h"

#include <stdlib.h>
#include <string.h>

enum { DECODED_STORAGE_WORDS = 64 };

static void decode_then_encode_must_reproduce_the_input(const rc3ds_layout *layout,
                                                        const uint8_t *data, size_t size)
{
    uint64_t decoded[DECODED_STORAGE_WORDS];
    uint8_t *encoded;
    size_t written = 0;

    if (rc3ds_message_decode(layout, data, size, decoded) != RC3DS_MESSAGE_OK)
        return;

    encoded = malloc(size == 0 ? 1 : size);
    if (rc3ds_message_encode(layout, decoded, encoded, size, &written) != RC3DS_MESSAGE_OK ||
        written != size || memcmp(encoded, data, size) != 0)
        abort();
    free(encoded);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    for (size_t i = 0; i < RC3DS_LAYOUT_COUNT; i++)
        decode_then_encode_must_reproduce_the_input(RC3DS_LAYOUTS[i], data, size);
    return 0;
}
