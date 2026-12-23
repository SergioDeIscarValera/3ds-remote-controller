#include "rc3ds/server.h"

#include "rc3ds/messages.h"

#include <string.h>

/* Less than a millisecond of an Old 3DS seals fewer bytes. */
#define LARGE_PAYLOAD 0x1000u

typedef struct {
    rc3ds_session *session;
    const uint8_t *header;
    uint8_t *payload;
    size_t length;
    bool opened;
} cipher_work;

static void seal(void *context)
{
    cipher_work *frame = context;
    rc3ds_session_seal(frame->session, frame->header, frame->payload, frame->length);
}

static void open_sealed(void *context)
{
    cipher_work *frame = context;
    frame->opened =
        rc3ds_session_open(frame->session, frame->header, frame->payload, frame->length);
}

static void run(const rc3ds_server *server, void (*work)(void *context), cipher_work *frame)
{
    if (server->config.run_large != NULL && frame->length >= LARGE_PAYLOAD)
        server->config.run_large(work, frame);
    else
        work(frame);
}

static void write_frame(rc3ds_server *server, uint16_t type, uint32_t request_id,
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

    bool sealed = server->stage == RC3DS_SERVER_SEALED;
    size_t wire_length = payload_length + (sealed ? RC3DS_FRAME_TAG_SIZE : 0);
    rc3ds_frame_header header = {
        .kind = RC3DS_FRAME_RESPONSE,
        .type = type,
        .request_id = request_id,
        .payload_length = (uint32_t)wire_length,
    };
    rc3ds_frame_header_encode(&header, frame);
    if (sealed)
        run(server, seal,
            &(cipher_work){.session = &server->session,
                           .header = frame,
                           .payload = frame + RC3DS_FRAME_HEADER_SIZE,
                           .length = payload_length});
    if (!server->config.write(server->config.write_context, frame,
                              RC3DS_FRAME_HEADER_SIZE + wire_length))
        server->closed = true;
}

static void send_frame(rc3ds_server *server, uint16_t type, uint32_t request_id,
                       const rc3ds_layout *layout, const void *message)
{
    rc3ds_lock_take(&server->config.answering);
    write_frame(server, type, request_id, layout, message);
    rc3ds_lock_give(&server->config.answering);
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

static bool holds_sessions(const rc3ds_server *server)
{
    return server->config.security.find_key != NULL;
}

static void forget_secrets(rc3ds_server *server)
{
    memset(&server->secrets, 0, sizeof server->secrets);
}

static void handle_session_begin(const rc3ds_request *request)
{
    rc3ds_server *server = request->server;
    const rc3ds_security *security = &server->config.security;
    rc3ds_session_begin_request begin;
    uint8_t proof[RC3DS_SESSION_PROOF_SIZE];

    if (!rc3ds_request_decode(request, &RC3DS_SESSION_BEGIN_REQUEST_LAYOUT, &begin))
        return;
    if (server->stage != RC3DS_SERVER_PLAIN) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "a session has begun");
        return;
    }
    if (begin.pairing_id.length != RC3DS_PAIRING_ID_SIZE ||
        begin.client_nonce.length != RC3DS_SESSION_NONCE_SIZE) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_ARGUMENT,
                           "the pairing id and the nonce must be 16 bytes");
        return;
    }
    if (!security->find_key(security->context, begin.pairing_id.data, server->secrets.key)) {
        forget_secrets(server);
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_NOT_PAIRED,
                           "this host is not paired with this console");
        return;
    }

    memcpy(server->secrets.id, begin.pairing_id.data, RC3DS_PAIRING_ID_SIZE);
    memcpy(server->secrets.client_nonce, begin.client_nonce.data, RC3DS_SESSION_NONCE_SIZE);
    security->random(security->context, server->secrets.console_nonce, RC3DS_SESSION_NONCE_SIZE);
    rc3ds_session_proof(&server->secrets, RC3DS_SESSION_CONSOLE, proof);
    server->stage = RC3DS_SERVER_PROVING;

    rc3ds_session_begin_response response = {
        .console_nonce = {server->secrets.console_nonce, RC3DS_SESSION_NONCE_SIZE},
        .proof = {proof, RC3DS_SESSION_PROOF_SIZE},
    };
    rc3ds_request_reply(request, &RC3DS_SESSION_BEGIN_RESPONSE_LAYOUT, &response);
}

static void handle_session_proof(const rc3ds_request *request)
{
    rc3ds_server *server = request->server;
    rc3ds_session_proof_request proof;

    if (!rc3ds_request_decode(request, &RC3DS_SESSION_PROOF_REQUEST_LAYOUT, &proof))
        return;
    if (server->stage != RC3DS_SERVER_PROVING) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_INVALID_STATE, "no session has begun");
        return;
    }
    if (proof.proof.length != RC3DS_SESSION_PROOF_SIZE ||
        !rc3ds_session_proof_matches(&server->secrets, RC3DS_SESSION_CLIENT, proof.proof.data)) {
        forget_secrets(server);
        server->stage = RC3DS_SERVER_PLAIN;
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_NOT_PAIRED, "the proof does not match");
        server->closed = true;
        return;
    }

    rc3ds_request_reply(request, &RC3DS_SESSION_PROOF_RESPONSE_LAYOUT, NULL);
    rc3ds_session_start(&server->session, &server->secrets, RC3DS_SESSION_CONSOLE);
    forget_secrets(server);
    server->stage = RC3DS_SERVER_SEALED;
}

static bool allowed_before_a_session(uint16_t type)
{
    switch (type) {
    case RC3DS_TYPE_HELLO:
    case RC3DS_TYPE_PAIR_BEGIN:
    case RC3DS_TYPE_PAIR_FINISH:
    case RC3DS_TYPE_SESSION_BEGIN:
    case RC3DS_TYPE_SESSION_PROOF:
        return true;
    default:
        return false;
    }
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
    const rc3ds_server *server = request->server;

    if (holds_sessions(server) && server->stage != RC3DS_SERVER_SEALED &&
        !allowed_before_a_session(request->type)) {
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_NOT_PAIRED,
                           "pair this host with rc3ds pair, then begin a session");
        return;
    }
    switch (request->type) {
    case RC3DS_TYPE_HELLO:
        handle_hello(request);
        return;
    case RC3DS_TYPE_PING:
        handle_ping(request);
        return;
    case RC3DS_TYPE_SESSION_BEGIN:
    case RC3DS_TYPE_SESSION_PROOF:
        if (holds_sessions(server)) {
            if (request->type == RC3DS_TYPE_SESSION_BEGIN)
                handle_session_begin(request);
            else
                handle_session_proof(request);
            return;
        }
        rc3ds_request_fail(request, RC3DS_ERROR_CODE_UNKNOWN_TYPE, "this server holds no sessions");
        return;
    default:
        route = find_route(request->server, request->type);
        if (route != NULL)
            route->handle(route->context, request);
        else
            rc3ds_request_fail(request, RC3DS_ERROR_CODE_UNKNOWN_TYPE, "no handler for this type");
    }
}

/* Opens a sealed frame in place and gives its message's length, or closes the connection. */
static bool open_frame(rc3ds_server *server, const rc3ds_frame_header *header, size_t *length)
{
    uint8_t encoded[RC3DS_FRAME_HEADER_SIZE];
    *length = header->payload_length;
    if (server->stage != RC3DS_SERVER_SEALED) {
        if (*length <= RC3DS_FRAME_MAX_PAYLOAD)
            return true;
        server->closed = true;
        return false;
    }
    rc3ds_frame_header_encode(header, encoded);
    cipher_work sealed = {.session = &server->session,
                          .header = encoded,
                          .payload = server->config.incoming,
                          .length = *length};
    run(server, open_sealed, &sealed);
    if (!sealed.opened) {
        server->closed = true;
        return false;
    }
    *length -= RC3DS_FRAME_TAG_SIZE;
    return true;
}

static void on_frame(void *context, const rc3ds_frame_header *header, const uint8_t *payload)
{
    rc3ds_server *server = context;
    size_t length;
    if (server->closed || !open_frame(server, header, &length))
        return;

    rc3ds_request request = {
        .server = server,
        .type = header->type,
        .id = header->request_id,
        .payload = payload,
        .length = length,
    };

    if (header->kind != RC3DS_FRAME_REQUEST || header->more_follows)
        rc3ds_request_fail(&request, RC3DS_ERROR_CODE_NOT_A_REQUEST, "expected a single request");
    else
        dispatch(&request);
}

void rc3ds_server_init(rc3ds_server *server, const rc3ds_server_config *config)
{
    memset(server, 0, sizeof *server);
    server->config = *config;
    server->closed = false;
    server->stage = RC3DS_SERVER_PLAIN;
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

void rc3ds_server_end(rc3ds_server *server)
{
    forget_secrets(server);
    rc3ds_session_end(&server->session);
    server->stage = RC3DS_SERVER_PLAIN;
}
