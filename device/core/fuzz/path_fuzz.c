#include "rc3ds/path.h"

#include <stdlib.h>
#include <string.h>

static bool has_component(const char *path, const char *component)
{
    size_t length = strlen(component);
    for (const char *at = strchr(path, '/'); at != NULL; at = strchr(at + 1, '/')) {
        if (strncmp(at + 1, component, length) == 0 &&
            (at[1 + length] == '/' || at[1 + length] == '\0'))
            return true;
    }
    return false;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    char out[RC3DS_PATH_CAPACITY];
    rc3ds_span path = {data, (uint32_t)size};

    if (size > UINT32_MAX || !rc3ds_path_copy(path, out))
        return 0;
    if (strlen(out) != size || memcmp(out, data, size) != 0 || out[0] != '/' ||
        strchr(out, '\\') != NULL || strchr(out, ':') != NULL || has_component(out, "..") ||
        has_component(out, ".") || (size > 1 && has_component(out, "")))
        abort();
    return 0;
}
