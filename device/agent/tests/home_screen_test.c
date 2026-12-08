#include "check.h"
#include "rc3ds/home_screen.h"

#include <string.h>

enum { WIDTH = 400, HEIGHT = 240, PIXEL_SIZE = 3, SCREEN_BYTES = WIDTH * HEIGHT * PIXEL_SIZE };

static const uint64_t AGENT_TITLE_ID = 0x000400000F3D5A00;
static const uint64_t GAME_TITLE_ID = 0x000400000F3D5B00;

static uint8_t pixels[SCREEN_BYTES];
static uint8_t before[SCREEN_BYTES];
static rc3ds_canvas canvas = {pixels, WIDTH, HEIGHT};
static const rc3ds_home_identity IDENTITY = {
    .address = "192.168.1.64", .port = 33300, .build = 380, .discoverable = true, .name = "3ds"};

static rc3ds_colour colour_at(int x, int y)
{
    const uint8_t *pixel = pixels + ((size_t)x * HEIGHT + (size_t)(HEIGHT - 1 - y)) * PIXEL_SIZE;
    return (rc3ds_colour){pixel[2], pixel[1], pixel[0]};
}

static bool same_colour(rc3ds_colour a, rc3ds_colour b)
{
    return a.red == b.red && a.green == b.green && a.blue == b.blue;
}

static bool inside(rc3ds_rect area, int x, int y)
{
    return x >= area.x && x < area.x + area.width && y >= area.y && y < area.y + area.height;
}

/* Whether every pixel that changed since before lies inside area, and at least one did. */
static bool only_changed_inside(rc3ds_rect area)
{
    bool changed = false;
    for (int x = 0; x < WIDTH; x++) {
        for (int y = 0; y < HEIGHT; y++) {
            size_t offset = ((size_t)x * HEIGHT + (size_t)(HEIGHT - 1 - y)) * PIXEL_SIZE;
            if (memcmp(pixels + offset, before + offset, PIXEL_SIZE) == 0)
                continue;
            if (!inside(area, x, y))
                return false;
            changed = true;
        }
    }
    return changed;
}

static rc3ds_agent idle_agent(void)
{
    rc3ds_agent agent;
    memset(&agent, 0, sizeof agent);
    agent.own_title_id = AGENT_TITLE_ID;
    return agent;
}

static rc3ds_home_state state_of(const rc3ds_agent *agent, bool listening, bool connected,
                                 uint64_t launching)
{
    bool updated = false;
    return rc3ds_home_state_of(agent, listening, connected, launching, &updated);
}

static void the_background_covers_the_screen_exactly(void)
{
    uint32_t pixel_count = 0;
    for (uint32_t run = 0; run < RC3DS_HOME_BACKGROUND.run_count; run++)
        pixel_count += RC3DS_HOME_BACKGROUND.runs[run * 2] + 1u;
    CHECK(pixel_count == WIDTH * HEIGHT);

    memset(pixels, 0xEE, sizeof pixels);
    rc3ds_canvas_draw_image(&canvas, &RC3DS_HOME_BACKGROUND);
    CHECK(same_colour(colour_at(0, 0), RC3DS_BRAND_INK));
    CHECK(same_colour(colour_at(WIDTH - 1, HEIGHT - 1), RC3DS_BRAND_INK));
    rc3ds_rect panel = RC3DS_HOME_PANEL, footer = RC3DS_HOME_FOOTER;
    CHECK(same_colour(colour_at(panel.x, panel.y), RC3DS_BRAND_CARD));
    CHECK(same_colour(colour_at(panel.x + panel.width - 1, panel.y + panel.height - 1),
                      RC3DS_BRAND_CARD));
    CHECK(same_colour(colour_at(footer.x, footer.y + footer.height - 1), RC3DS_BRAND_INK));
}

static void the_state_follows_what_the_agent_does(void)
{
    rc3ds_agent agent = idle_agent();
    rc3ds_home_state state = state_of(&agent, true, false, 0);
    CHECK(state.status == RC3DS_HOME_WAITING);
    CHECK(state_of(&agent, true, true, 0).status == RC3DS_HOME_CONNECTED);
    CHECK(state_of(&agent, false, true, 0).status == RC3DS_HOME_NOT_LISTENING);

    agent.install = (rc3ds_install){
        .active = true, .announced_size = 400, .title_id = GAME_TITLE_ID, .received = 170};
    state = state_of(&agent, true, true, 0);
    CHECK(state.status == RC3DS_HOME_INSTALLING);
    CHECK(state.title_id == GAME_TITLE_ID && state.percent == 42);

    agent.pairing.stage = RC3DS_PAIRING_ASKING;
    agent.pairing.code = 42917;
    strcpy(agent.pairing.host, "workstation");
    state = state_of(&agent, true, true, 0);
    CHECK(state.status == RC3DS_HOME_PAIRING);
    CHECK(state.code == 42917 && strcmp(state.host, "workstation") == 0);

    state = state_of(&agent, true, true, GAME_TITLE_ID);
    CHECK(state.status == RC3DS_HOME_LAUNCHING && state.title_id == GAME_TITLE_ID);
    CHECK(state_of(&agent, true, true, AGENT_TITLE_ID).status == RC3DS_HOME_LAUNCHING);
    agent.updating = true;
    CHECK(state_of(&agent, true, true, AGENT_TITLE_ID).status == RC3DS_HOME_UPDATING);
}

static void an_install_of_nothing_shows_no_progress(void)
{
    rc3ds_agent agent = idle_agent();
    agent.install = (rc3ds_install){.active = true, .title_id = GAME_TITLE_ID};
    CHECK(state_of(&agent, true, true, 0).percent == 0);
}

static void an_update_is_told_until_the_agent_does_something_else(void)
{
    rc3ds_agent agent = idle_agent();
    bool updated = true;

    rc3ds_home_state state = rc3ds_home_state_of(&agent, true, false, 0, &updated);
    CHECK(state.status == RC3DS_HOME_UPDATED && !state.connected && updated);
    state = rc3ds_home_state_of(&agent, true, true, 0, &updated);
    CHECK(state.status == RC3DS_HOME_UPDATED && state.connected && updated);

    agent.install = (rc3ds_install){.active = true, .announced_size = 4, .title_id = GAME_TITLE_ID};
    CHECK(rc3ds_home_state_of(&agent, true, true, 0, &updated).status == RC3DS_HOME_INSTALLING);
    CHECK(!updated);
    agent.install.active = false;
    CHECK(rc3ds_home_state_of(&agent, true, true, 0, &updated).status == RC3DS_HOME_CONNECTED);
}

static void draws_everything_once_then_only_the_panel_when_the_state_changes(void)
{
    rc3ds_home_screen screen = {0};
    rc3ds_home_state waiting = {.status = RC3DS_HOME_WAITING};
    rc3ds_home_state installing = {
        .status = RC3DS_HOME_INSTALLING, .title_id = GAME_TITLE_ID, .percent = 10};

    memset(pixels, 0, sizeof pixels);
    CHECK(rc3ds_home_screen_update(&screen, &canvas, &waiting, &IDENTITY));
    CHECK(same_colour(colour_at(0, 0), RC3DS_BRAND_INK));

    memcpy(before, pixels, sizeof pixels);
    CHECK(!rc3ds_home_screen_update(&screen, &canvas, &waiting, &IDENTITY));
    CHECK(memcmp(before, pixels, sizeof pixels) == 0);

    CHECK(rc3ds_home_screen_update(&screen, &canvas, &installing, &IDENTITY));
    CHECK(only_changed_inside(RC3DS_HOME_PANEL));

    memcpy(before, pixels, sizeof pixels);
    installing.percent = 11;
    CHECK(rc3ds_home_screen_update(&screen, &canvas, &installing, &IDENTITY));
    CHECK(only_changed_inside(RC3DS_HOME_PANEL));
}

static void every_state_stays_inside_its_panel(void)
{
    rc3ds_home_state states[] = {
        {.status = RC3DS_HOME_WAITING},
        {.status = RC3DS_HOME_CONNECTED},
        {.status = RC3DS_HOME_PAIRING, .code = 999999, .host = "the-workstation-under-the-stairs"},
        {.status = RC3DS_HOME_INSTALLING, .title_id = UINT64_MAX, .percent = 100},
        {.status = RC3DS_HOME_LAUNCHING, .title_id = UINT64_MAX},
        {.status = RC3DS_HOME_UPDATING, .title_id = AGENT_TITLE_ID},
        {.status = RC3DS_HOME_UPDATED, .connected = true},
        {.status = RC3DS_HOME_NOT_LISTENING},
    };
    rc3ds_home_identity hidden = IDENTITY;
    hidden.discoverable = false;
    for (size_t index = 0; index < sizeof states / sizeof states[0]; index++) {
        rc3ds_home_screen screen = {0};
        rc3ds_home_state blank = {.status = RC3DS_HOME_CONNECTED, .host = "-"};
        rc3ds_home_screen_update(&screen, &canvas, &blank, &hidden);
        rc3ds_canvas_fill(&canvas, RC3DS_HOME_PANEL, RC3DS_BRAND_CARD);
        memcpy(before, pixels, sizeof pixels);
        rc3ds_home_screen_update(&screen, &canvas, &states[index], &hidden);
        CHECK(only_changed_inside(RC3DS_HOME_PANEL));
    }
}

static void text_too_wide_is_cut_short(void)
{
    char out[64];
    rc3ds_text_fit(&RC3DS_FONT_TEXT, "short", 200, out, sizeof out);
    CHECK(strcmp(out, "short") == 0);

    rc3ds_text_fit(&RC3DS_FONT_TEXT, "a line far too long for the room it was given", 120, out,
                   sizeof out);
    CHECK(rc3ds_text_width(&RC3DS_FONT_TEXT, out) <= 120);
    CHECK(strlen(out) > 3 && strcmp(out + strlen(out) - 3, "...") == 0);

    rc3ds_text_fit(&RC3DS_FONT_TEXT, "fits the width but not the buffer", 1000, out, 8);
    CHECK(strlen(out) == 7 && strcmp(out + 4, "...") == 0);

    rc3ds_text_fit(&RC3DS_FONT_TEXT, "too long", 1000, out, 3);
    CHECK(out[0] == '\0');
    rc3ds_text_fit(&RC3DS_FONT_TEXT, "ok", 1000, out, 3);
    CHECK(strcmp(out, "ok") == 0);
}

static void drawing_beyond_the_edges_writes_nothing_outside(void)
{
    static uint8_t guarded[SCREEN_BYTES + 64];
    rc3ds_canvas small = {guarded, WIDTH, HEIGHT};
    memset(guarded, 0x5A, sizeof guarded);

    rc3ds_canvas_fill(&small, (rc3ds_rect){390, 230, 100, 100}, RC3DS_BRAND_GOLD);
    rc3ds_canvas_write(&small, &RC3DS_FONT_CODE, 380, 220, "123 456", RC3DS_BRAND_GOLD,
                       RC3DS_BRAND_INK);
    rc3ds_canvas_write(&small, &RC3DS_FONT_CODE, -30, -20, "123", RC3DS_BRAND_GOLD,
                       RC3DS_BRAND_INK);
    for (size_t index = SCREEN_BYTES; index < sizeof guarded; index++)
        CHECK(guarded[index] == 0x5A);
}

int main(void)
{
    RUN(the_background_covers_the_screen_exactly);
    RUN(the_state_follows_what_the_agent_does);
    RUN(an_install_of_nothing_shows_no_progress);
    RUN(an_update_is_told_until_the_agent_does_something_else);
    RUN(draws_everything_once_then_only_the_panel_when_the_state_changes);
    RUN(every_state_stays_inside_its_panel);
    RUN(text_too_wide_is_cut_short);
    RUN(drawing_beyond_the_edges_writes_nothing_outside);
    return check_failures == 0 ? 0 : 1;
}
