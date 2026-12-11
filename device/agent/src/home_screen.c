#include "rc3ds/home_screen.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

enum {
    LINE_CAPACITY = 96,
    HEADLINE_Y = 12,
    DETAIL_Y = 52,
    BAR_Y = 44,
    BAR_HEIGHT = 4,
    PADDING = 8,
    CODE_Y = 28,
    ANSWER_X = 176,
    ANSWER_Y = 38,
    ANSWER_GAP = 18,
};

rc3ds_home_state rc3ds_home_state_of(const rc3ds_agent *agent, bool listening, bool connected,
                                     uint64_t launching, bool *updated)
{
    rc3ds_home_state state = {.status = RC3DS_HOME_WAITING};
    const char *host = NULL;
    uint32_t code = 0;

    if (!listening) {
        state.status = RC3DS_HOME_NOT_LISTENING;
    } else if (launching != 0) {
        bool update = launching == agent->own_title_id && agent->updating;
        state.status = update ? RC3DS_HOME_UPDATING : RC3DS_HOME_LAUNCHING;
        state.title_id = launching;
    } else if (rc3ds_pairing_question(&agent->pairing, &host, &code)) {
        state.status = RC3DS_HOME_PAIRING;
        state.code = code;
        snprintf(state.host, sizeof state.host, "%s", host);
    } else if (agent->install.active) {
        state.status = RC3DS_HOME_INSTALLING;
        state.title_id = agent->install.title_id;
        uint64_t size = agent->install.announced_size;
        state.percent = (uint8_t)(size == 0 ? 0 : (uint64_t)agent->install.received * 100 / size);
    } else if (connected) {
        state.status = RC3DS_HOME_CONNECTED;
    }
    bool idle = state.status == RC3DS_HOME_WAITING || state.status == RC3DS_HOME_CONNECTED;
    if (!idle)
        *updated = false;
    else if (*updated)
        state = (rc3ds_home_state){.status = RC3DS_HOME_UPDATED, .connected = connected};
    return state;
}

bool rc3ds_home_state_equal(const rc3ds_home_state *a, const rc3ds_home_state *b)
{
    return a->status == b->status && a->title_id == b->title_id && a->percent == b->percent &&
           a->code == b->code && a->connected == b->connected && strcmp(a->host, b->host) == 0;
}

typedef struct {
    rc3ds_canvas *canvas;
    rc3ds_rect area;
} panel;

static void write_fitted(const panel *at, const rc3ds_font *font, int x, int y, const char *text,
                         rc3ds_colour ink)
{
    char fitted[LINE_CAPACITY];
    rc3ds_text_fit(font, text, at->area.width - x - PADDING, fitted, sizeof fitted);
    rc3ds_canvas_write(at->canvas, font, at->area.x + x, at->area.y + y, fitted, ink,
                       RC3DS_BRAND_CARD);
}

static void headline(const panel *at, const char *text, rc3ds_colour ink)
{
    write_fitted(at, &RC3DS_FONT_TEXT, PADDING, HEADLINE_Y, text, ink);
}

static void detail(const panel *at, const char *text)
{
    write_fitted(at, &RC3DS_FONT_DETAIL, PADDING, DETAIL_Y, text, RC3DS_BRAND_DIM);
}

static void progress(const panel *at, uint8_t percent)
{
    uint16_t width = (uint16_t)(at->area.width - 2 * PADDING);
    rc3ds_rect track = {(uint16_t)(at->area.x + PADDING), (uint16_t)(at->area.y + BAR_Y), width,
                        BAR_HEIGHT};
    rc3ds_canvas_fill(at->canvas, track, RC3DS_BRAND_EDGE);
    track.width = (uint16_t)(width * (percent > 100 ? 100 : percent) / 100);
    rc3ds_canvas_fill(at->canvas, track, RC3DS_BRAND_GOLD);
}

static void draw_pairing(const panel *at, const rc3ds_home_state *state)
{
    char line[LINE_CAPACITY];
    snprintf(line, sizeof line, "Pair with \"%s\"?", state->host);
    write_fitted(at, &RC3DS_FONT_TEXT, PADDING, 4, line, RC3DS_BRAND_GOLD);
    snprintf(line, sizeof line, "%03" PRIu32 " %03" PRIu32, state->code / 1000 % 1000,
             state->code % 1000);
    rc3ds_canvas_write(at->canvas, &RC3DS_FONT_CODE, at->area.x + PADDING, at->area.y + CODE_Y,
                       line, RC3DS_BRAND_CREAM, RC3DS_BRAND_CARD);
    write_fitted(at, &RC3DS_FONT_DETAIL, ANSWER_X, ANSWER_Y, "A  if the host shows it",
                 RC3DS_BRAND_CREAM);
    write_fitted(at, &RC3DS_FONT_DETAIL, ANSWER_X, ANSWER_Y + ANSWER_GAP, "B  if it does not",
                 RC3DS_BRAND_DIM);
}

static void draw_panel(const panel *at, const rc3ds_home_state *state,
                       const rc3ds_home_identity *identity)
{
    char line[LINE_CAPACITY];

    rc3ds_canvas_fill(at->canvas, at->area, RC3DS_BRAND_CARD);
    switch (state->status) {
    case RC3DS_HOME_WAITING:
        headline(at, "Waiting for a host", RC3DS_BRAND_CREAM);
        if (identity->discoverable)
            snprintf(line, sizeof line, "Discoverable as \"%s\"", identity->name);
        else
            snprintf(line, sizeof line, "Discovery is off: hosts need the address below");
        detail(at, line);
        break;
    case RC3DS_HOME_CONNECTED:
        headline(at, "Host connected", RC3DS_BRAND_GOLD);
        detail(at, "Serving rc3ds and rc3ds-mcp");
        break;
    case RC3DS_HOME_PAIRING:
        draw_pairing(at, state);
        break;
    case RC3DS_HOME_INSTALLING:
        snprintf(line, sizeof line, "Installing %016" PRIX64, state->title_id);
        headline(at, line, RC3DS_BRAND_CREAM);
        progress(at, state->percent);
        snprintf(line, sizeof line, "%u%%", (unsigned)state->percent);
        detail(at, line);
        break;
    case RC3DS_HOME_LAUNCHING:
        snprintf(line, sizeof line, "Launching %016" PRIX64, state->title_id);
        headline(at, line, RC3DS_BRAND_CREAM);
        detail(at, "The agent comes back when it ends");
        break;
    case RC3DS_HOME_UPDATING:
        headline(at, "Updating the agent", RC3DS_BRAND_GOLD);
        detail(at, "The new build starts in a few seconds");
        break;
    case RC3DS_HOME_UPDATED:
        snprintf(line, sizeof line, "Updated to build %" PRIu32, identity->build);
        headline(at, line, RC3DS_BRAND_GOLD);
        detail(at, state->connected ? "Host connected" : "Waiting for a host");
        break;
    case RC3DS_HOME_NOT_LISTENING:
        headline(at, "Not listening", RC3DS_BRAND_BLOOD);
        snprintf(line, sizeof line, "Port %u could not be opened; is wireless on?",
                 (unsigned)identity->port);
        detail(at, line);
        break;
    }
}

static void draw_footer(rc3ds_canvas *canvas, const rc3ds_home_identity *identity)
{
    char line[LINE_CAPACITY];
    rc3ds_rect area = RC3DS_HOME_FOOTER;

    rc3ds_canvas_fill(canvas, area, RC3DS_BRAND_INK);
    snprintf(line, sizeof line, "%s:%u", identity->address, (unsigned)identity->port);
    rc3ds_canvas_write(canvas, &RC3DS_FONT_DETAIL, area.x, area.y, line, RC3DS_BRAND_DIM,
                       RC3DS_BRAND_INK);
    snprintf(line, sizeof line, "build %" PRIu32, identity->build);
    rc3ds_canvas_write(canvas, &RC3DS_FONT_DETAIL,
                       area.x + area.width - rc3ds_text_width(&RC3DS_FONT_DETAIL, line), area.y,
                       line, RC3DS_BRAND_DIM, RC3DS_BRAND_INK);
}

bool rc3ds_home_screen_update(rc3ds_home_screen *screen, rc3ds_canvas *canvas,
                              const rc3ds_home_state *state, const rc3ds_home_identity *identity)
{
    if (screen->drawn && rc3ds_home_state_equal(&screen->shown, state))
        return false;
    if (!screen->drawn) {
        rc3ds_canvas_draw_image(canvas, &RC3DS_HOME_BACKGROUND);
        draw_footer(canvas, identity);
    }
    panel at = {canvas, RC3DS_HOME_PANEL};
    draw_panel(&at, state, identity);
    screen->shown = *state;
    screen->drawn = true;
    return true;
}
