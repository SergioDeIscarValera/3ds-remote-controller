#ifndef RC3DS_AGENT_H
#define RC3DS_AGENT_H

#include "rc3ds/file_service.h"
#include "rc3ds/pairing.h"
#include "rc3ds/platform.h"
#include "rc3ds/server.h"

#include <stdbool.h>

#define RC3DS_AGENT_OWN_ROUTE_COUNT 7
#define RC3DS_AGENT_ROUTE_COUNT                                                                    \
    (RC3DS_AGENT_OWN_ROUTE_COUNT + RC3DS_FILE_ROUTE_COUNT + RC3DS_PAIRING_ROUTE_COUNT)

typedef struct {
    bool active;
    uint32_t announced_size;
    uint32_t received;
    uint32_t started_ms;
} rc3ds_install;

typedef struct {
    const rc3ds_platform *platform;
    rc3ds_install install;
    rc3ds_file_service files;
    rc3ds_pairing_service pairing;
    rc3ds_route routes[RC3DS_AGENT_ROUTE_COUNT];
} rc3ds_agent;

/* The platform and file system must outlive the agent. Pass agent->routes to the server
   configuration. */
void rc3ds_agent_init(rc3ds_agent *agent, const rc3ds_platform *platform,
                      const rc3ds_file_system *files);

/* Abandons an install, a file write or a pairing the client left unfinished. */
void rc3ds_agent_connection_closed(rc3ds_agent *agent);

#endif
