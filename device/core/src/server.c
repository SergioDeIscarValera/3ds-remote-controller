#include "rc3ds/server.h"

#include "rc3ds/messages.h"

#include <string.h>

static void send_frame(rc3ds_server *server, uint16_t type, uint32_t request_id,
                       const rc3ds_layout *layout, const void *message)
{
    uint8_t *frame = server->config.outgoing;
    size_t payload_length = 0;

    if (server->closed)
        return;
    if (rc3ds_message_encode(layout, message, frame + RC3DS_FRAME_HEADER_SIZE,
                             RC3DS_FRAME_MAX_PAYLOAD, &payload_length) != RC3DS_MESSAGE_OK) {
        server->closed = true;
        return;
    }

    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_RESPONSE,
        .type = type,
        .request_id = request_id,
        .payload_length = (uint32_t)payload_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    if (!server->config.write(server->config.write_context, frame,
                              RC3DS_FRAME_HEADER_SIZE + payload_length))
        server->closed = true;
}

static void send_error(rc3ds_server *server, uint32_t request_id, uint16_t code,
                       uint32_t platform_result, const char *detail)
{
    rc3ds_error_response error = {
        .code = code,
        .platform_result = platform_result,
        .detail = {(const uint8_t *)detail, (uint32_t)strlen(detail)},
    };
    send_frame(server, RC3DS_TYPE_ERROR, request_id, &RC3DS_ERROR_RESPONSE_LAYOUT, &error);
}

bool rc3ds_request_decode(const rc3ds_request *request, const rc3ds_layout *layout, void *message)
{
    if (rc3ds_message_decode(layout, request->payload, request->length, message) ==
        RC3DS_MESSAGE_OK)
        return true;
    rc3ds_request_fail(request, RC3DS_ERROR_CODE_MALFORMED_PAYLOAD, "payload does not decode");
    return false;
}

void rc3ds_request_reply(const rc3ds_request *request, const rc3ds_layout *layout,
                         const void *message)
{
    send_frame(request->server, request->type, request->id, layout, message);
}

void rc3ds_request_fail(const rc3ds_request *request, uint16_t error_code, const char *detail)
{
    send_error(request->server, request->id, error_code, 0, detail);
}

void rc3ds_request_fail_platform(const rc3ds_request *request, uint32_t platform_result,
                                 const char *detail)
{
    send_error(request->server, request->id, RC3DS_ERROR_CODE_OPERATION_FAILED, platform_result,
               detail);
}

static void handle_hello(const rc3ds_request *request)
{
    const rc3ds_identity *identity = &request->server->config.identity;
    rc3ds_hello_request hello;
    if (!rc3ds_request_decode(request, &RC3DS_HELLO_REQUEST_LAYOUT, &hello))
        return;

    rc3ds_hello_response response = {
        .role = identity->role,
        .build = identity->build,
        .title_id = identity->title_id,
        .features = identity->features,
        .console_id = identity->console_id,
    };
    rc3ds_request_reply(request, &RC3DS_HELLO_RESPONSE_LAYOUT, &response);
}

static void handle_ping(const rc3ds_request *request)
{
    rc3ds_ping_request ping;
    if (!rc3ds_request_decode(request, &RC3DS_PING_REQUEST_LAYOUT, &ping))
        return;

    rc3ds_ping_response pong = {.token = ping.token};
    rc3ds_request_reply(request, &RC3DS_PING_RESPONSE_LAYOUT, &pong);
}

static const rc3ds_route *find_route(const rc3ds_server *server, uint16_t type)
{
    for (size_t i = 0; i < server->config.route_count; i++) {
        if (server->config.routes[i].type == type)
            return &server->config.routes[i];
    }
    return NULL;
}

static void dispatch(const rc3ds_request *request)
{
    const rc3ds_route *route;

    switch (request->type) {
    case RC3DS_TYPE_HELLO:
        handle_hello(request);
        return;
    case RC3DS_TYPE_PING:
        handle_ping(request);
        return;
    default:
        route = find_route(request->server, request->type);
        if (route != NULL)
            route->handle(route->context, request);
        else
            rc3ds_request_fail(request, RC3DS_ERROR_CODE_UNKNOWN_TYPE, "no handler for this type");
    }
}

static void on_frame(void *context, const rc3ds_frame_header *header, const uint8_t *payload)
{
    rc3ds_request request = {
        .server = context,
        .type = header->type,
        .id = header->request_id,
        .payload = payload,
        .length = header->payload_length,
    };

    if (header->kind != RC3DS_FRAME_REQUEST || header->more_follows)
        rc3ds_request_fail(&request, RC3DS_ERROR_CODE_NOT_A_REQUEST, "expected a single request");
    else
        dispatch(&request);
}

void rc3ds_server_init(rc3ds_server *server, const rc3ds_server_config *config)
{
    server->config = *config;
    server->closed = false;
    rc3ds_receiver_init(&server->receiver, config->incoming, on_frame, server);
}

bool rc3ds_server_feed(rc3ds_server *server, const uint8_t *data, size_t size)
{
    if (server->closed)
        return false;

    rc3ds_frame_status status = rc3ds_receiver_feed(&server->receiver, data, size);
    if (status == RC3DS_FRAME_UNSUPPORTED_VERSION)
        send_error(server, 0, RC3DS_ERROR_CODE_UNSUPPORTED_VERSION, 0, "protocol version mismatch");
    if (status != RC3DS_FRAME_OK)
        server->closed = true;
    return !server->closed;
}
