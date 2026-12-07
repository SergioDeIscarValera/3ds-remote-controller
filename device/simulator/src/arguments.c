#include "arguments.h"

#include <stdio.h>
#include <stdlib.h>

static bool parse_port(const char *text, uint16_t *port)
{
    char *end = NULL;
    unsigned long value = strtoul(text, &end, 10);
    if (*text == '\0' || *end != '\0' || value > UINT16_MAX)
        return false;
    *port = (uint16_t)value;
    return true;
}

bool simulator_arguments(int argc, char **argv, uint16_t *port, const char **directory)
{
    *port = 0;
    *directory = argc == 3 ? argv[2] : ".";
    if (argc <= 3 && (argc < 2 || parse_port(argv[1], port)))
        return true;
    fprintf(stderr, "usage: %s [port [state-directory]]\n", argv[0]);
    return false;
}
