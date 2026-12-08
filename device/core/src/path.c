#include "rc3ds/path.h"

#include <string.h>

static bool is_forbidden(uint8_t byte)
{
    return byte == '\0' || byte == '\\' || byte == ':';
}

static bool is_acceptable_component(const uint8_t *start, size_t length)
{
    bool is_dot = length == 1 && start[0] == '.';
    bool is_dot_dot = length == 2 && start[0] == '.' && start[1] == '.';
    return length > 0 && !is_dot && !is_dot_dot;
}

static bool is_valid(rc3ds_span path)
{
    size_t component_start = 1;

    if (path.length == 0 || path.length > RC3DS_PATH_MAX_LENGTH || path.data[0] != '/')
        return false;
    if (path.length == 1)
        return true;
    for (size_t i = 1; i <= path.length; i++) {
        if (i < path.length && is_forbidden(path.data[i]))
            return false;
        if (i < path.length && path.data[i] != '/')
            continue;
        if (!is_acceptable_component(path.data + component_start, i - component_start))
            return false;
        component_start = i + 1;
    }
    return true;
}

bool rc3ds_path_copy(rc3ds_span path, char out[RC3DS_PATH_CAPACITY])
{
    if (!is_valid(path))
        return false;
    memcpy(out, path.data, path.length);
    out[path.length] = '\0';
    return true;
}
