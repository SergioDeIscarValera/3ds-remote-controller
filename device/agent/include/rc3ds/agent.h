#ifndef RC3DS_AGENT_H
#define RC3DS_AGENT_H

#include "rc3ds/file_service.h"
#include "rc3ds/pairing.h"
#include "rc3ds/platform.h"
#include "rc3ds/screenshot_service.h"
#include "rc3ds/server.h"

#include <stdbool.h>

#define RC3DS_AGENT_OWN_ROUTE_COUNT 10
#define RC3DS_AGENT_ROUTE_COUNT                                                                    \
    (RC3DS_AGENT_OWN_ROUTE_COUNT + RC3DS_FILE_ROUTE_COUNT + RC3DS_PAIRING_ROUTE_COUNT)

typedef struct {
    bool active;
    uint32_t announced_size;
    uint64_t title_id;
    uint32_t received;
    uint32_t started_ms;
} rc3ds_install;

typedef struct {
    const rc3ds_platform *platform;
    uint64_t own_title_id;
    rc3ds_install install;
    bool updating; /* it installed itself and is about to launch the new build */
    rc3ds_file_service files;
    uint8_t file_data[RC3DS_FRAME_MAX_PAYLOAD];
    rc3ds_pairing_service pairing;
    rc3ds_screenshot_service screenshots;
    rc3ds_route routes[RC3DS_AGENT_ROUTE_COUNT];
} rc3ds_agent;

/* The platform and file system must outlive the agent. Pass agent->routes to the server
   configuration. An install of own_title_id launches the agent again once it is replied to. */
void rc3ds_agent_init(rc3ds_agent *agent, const rc3ds_platform *platform,
                      const rc3ds_file_system *files, uint64_t own_title_id);

/* Abandons an install, a file write or a pairing the client left unfinished. */
void rc3ds_agent_connection_closed(rc3ds_agent *agent);

#endif
