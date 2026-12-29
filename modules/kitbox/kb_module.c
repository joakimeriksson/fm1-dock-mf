/* SPDX-License-Identifier: GPL-3.0-only */
/* KITBOX: an 808 / 909-style drum machine, every voice synthesized (kb_engine.c), as a fm1-dock module.
 * The wrapper's pattern (strikes passed to the engine, the screen by kk_ui.h, the kit on the PRESETS encoder) is
 * fm1-dock's modules/robodrums rd_module.c (GPL-3.0-only, fm1-dock).
 *
 * This version (milestone 3 of 5, "steps"): the eleven voices, accent, the four kits, and a 16-step sequencer.
 *   Black keys     1 kick, 3 snare, 5 clap, 8 closed hat, 10 open hat, 13 cymbal, 15 low tom, 17 mid tom,
 *                  20 high tom, 22 rim, 25 cowbell: each strikes (velocity 99, never an accent) and selects its
 *                  voice (the white keys, KNOB1-4, FX and CC 20-24 edit it); all glow, the selected one is lit
 *   White keys     steps 1-16 of the selected voice: set or clear (silent). A set step glows, the playhead is lit
 *   PLAY           start from step 1, or stop; lit while running
 *   ENV            accent entry, lit while on: a white key then sets its step accented, accents a set step, or
 *                  takes the accent off again; accented steps are lit
 *   FX             the selected voice's 808 / 909 switch, lit on 909, off for the cowbell (it has one way only)
 *   KNOB1-4        the selected voice's tune, decay, tone, level
 *   SELECT         the tempo, 40-250 BPM (120 at the start)
 *   PRESETS        the kit: 808, 909, HYBRID, TIGHT (the pattern and the tempo stay)
 * MIDI, any channel: GM drums 35/36 kick, 37 rim, 38/40 snare, 39 clap, 41/43 low tom, 45/47 mid tom, 48/50 high
 * tom, 42/44 closed hat, 46 open hat (42 chokes 46), 49/51/57 cymbal, 56 cowbell; note off ignored; velocity sets
 * the level linearly, 100 or more plays an accent. Program change 0-3 the kit. CC 7 volume, CC 16 selects a voice
 * (0-10: kick, rim, snare, clap, LT, MT, HT, CH, OH, cym, cow), CC 20-23 its tune, decay, tone, level, CC 24 its
 * 808 (<64) / 909 switch (editing a voice edits the playing kit), CC 123 stops every voice (not the sequencer).
 * CC 64 is ignored (drums). */
#include "hb_module.h"
#include "kk_ui.h"
#include "kb_engine.h"

static const hb_host_t *H;
static kb_t kb;
static uint32_t sel, accent_on, drawn_sel = ~0u, drawn_mode = ~0u, drawn_kit = ~0u, screen_dirty = 1;
static uint32_t drawn_vals[4] = {~0u, ~0u, ~0u, ~0u}, drawn_status = ~0u;
static uint8_t drawn_step[KB_STEPS];            /* what each step's box shows (0xFF: nothing yet) */
static uint8_t shown[41];                       /* what each LED shows (0 off, 1 lit, 2 glow) */

static const char *const VNAME[KB_INSTR] = {"KICK", "RIM", "SNARE", "CLAP", "LOW TOM", "MID TOM", "HIGH TOM",
                                            "CLOSED HAT", "OPEN HAT", "CYMBAL", "COWBELL"};
/* the black keys, and the instrument each strikes */
#define N_BLACK 11
static const uint8_t BLACK_KEY[N_BLACK] = {1, 3, 5, 8, 10, 13, 15, 17, 20, 22, 25};
static const uint8_t BLACK_INS[N_BLACK] = {KB_KICK, KB_SNARE, KB_CLAP, KB_CH, KB_OH, KB_CYM, KB_LT, KB_MT, KB_HT,
                                           KB_RIM, KB_COW};
/* the white keys: steps 1-16 (docs/panel.md) */
static const uint8_t STEP_KEY[KB_STEPS] = {0, 2, 4, 6, 7, 9, 11, 12, 14, 16, 18, 19, 21, 23, 24, 26};
/* GM drum notes 35..57 to an instrument (0xFF none) */
static const uint8_t GM[23] = {
    KB_KICK, KB_KICK, KB_RIM, KB_SNARE, KB_CLAP, KB_SNARE, KB_LT, KB_CH, KB_LT, KB_CH, KB_MT,   /* 35..45 */
    KB_OH, KB_MT, KB_HT, KB_CYM, KB_HT, KB_CYM, 0xFF, 0xFF, 0xFF, 0xFF, KB_COW, KB_CYM,        /* 46..57 */
};
static const kk_prm_t VOICE[4] = {
    {"TUNE", KK_OFF(kb_vpar_t, tune), 0, 100, KK_NUM, 0, 0}, {"DECAY", KK_OFF(kb_vpar_t, decay), 0, 100, KK_NUM, 0, 0},
    {"TONE", KK_OFF(kb_vpar_t, tone), 0, 100, KK_NUM, 0, 0}, {"LEVEL", KK_OFF(kb_vpar_t, level), 0, 100, KK_NUM, 0, 0},
};
/* the controls, on the screen's last rows (kk_keys() gives them the SMK-37's names there) */
#define N_KEYS 5
static const kk_key_t KEYS[N_KEYS] = {{HB_BTN_PLAY, "RUN"}, {HB_BTN_ENV, "ACCENT"}, {HB_BTN_FX, "808/909"},
                                      {HB_ENC_SELECT | KK_ENC, "TEMPO"}, {HB_ENC_PRESETS | KK_ENC, "KIT"}};

static void note_on(uint32_t key, uint32_t vel)
{
    if (!vel || key < 35u || key > 57u) return;   /* note off (velocity 0) is ignored */
    if (GM[key - 35u] != 0xFFu) kb_hit(&kb, GM[key - 35u], vel);
}
static void load_kit(uint32_t n)
{
    if (n >= KB_N_KITS) return;
    kb_load_kit(&kb, n);
    screen_dirty = 1;
}
static void control(uint32_t num, uint32_t val)
{
    kb_vpar_t *p = &kb.kit.v[sel];
    uint8_t v100 = (uint8_t)(val * 100u / 127u);
    switch (num) {
    case 7: kb.ch_vol = (int32_t)(val * 65536u / 100u); break;
    case 16: if (val < KB_INSTR) sel = val; break;
    case 20: p->tune = v100; break;
    case 21: p->decay = v100; break;
    case 22: p->tone = v100; break;
    case 23: p->level = v100; break;
    case 24: p->mode = (uint8_t)(val >= 64u); break;
    case 120: case 123: kb_stop_all(&kb); break;
    default: return;                            /* CC 64 among them: drums have no sustain */
    }
    screen_dirty = 1;
}
static void midi(uint32_t st, uint32_t d1, uint32_t d2)
{
    switch (st & 0xF0u) {
    case 0x90: note_on(d1, d2); break;
    case 0xB0: control(d1, d2); break;
    case 0xC0: load_kit(d1); break;
    default: break;
    }
}
static void note(uint32_t ch, uint32_t key, uint32_t vel) { (void)ch; note_on(key, vel); }
static void cc(uint32_t ch, uint32_t num, uint32_t val) { (void)ch; control(num, val); }
static void render(int32_t *out, uint32_t n) { kb_render(&kb, out, n); }

/* a white key: an edit of the selected voice's step, never a strike */
static void white_key(uint32_t step)
{
    if (accent_on) kb_step_accent(&kb, sel, step);
    else kb_step_toggle(&kb, sel, step);
}
static void key_down(uint32_t id, int32_t vel)
{
    uint32_t i;
    for (i = 0; i < N_BLACK; i++)
        if (BLACK_KEY[i] == id) {
            sel = BLACK_INS[i];
            screen_dirty = 1;
            kb_hit(&kb, sel, vel > 0 && vel < 99 ? (uint32_t)vel : 99u);   /* never an accent */
            return;
        }
    for (i = 0; i < KB_STEPS; i++)
        if (STEP_KEY[i] == id) { white_key(i); return; }
}
static void button(uint32_t id)
{
    switch (id) {
    case HB_BTN_PLAY: kb_run(&kb, !kb.run_on); break;
    case HB_BTN_ENV: accent_on = !accent_on; break;
    case HB_BTN_FX:
        if (sel == KB_COW) break;               /* the cowbell has one way only */
        kb.kit.v[sel].mode = !kb.kit.v[sel].mode;
        screen_dirty = 1;
        break;
    default: break;
    }
}
static void encoder(uint32_t id, int32_t arg)
{
    switch (id) {
    case HB_ENC_SELECT:
        kb_tempo(&kb, kk_clamp((int32_t)kb.bpm + arg, (int32_t)KB_BPM_MIN, (int32_t)KB_BPM_MAX));
        break;
    case HB_ENC_KNOB1: case HB_ENC_KNOB2: case HB_ENC_KNOB3: case HB_ENC_KNOB4:
        kk_turn(&VOICE[id - HB_ENC_KNOB1], (uint8_t *)&kb.kit.v[sel], arg);
        screen_dirty = 1;
        break;
    case HB_ENC_PRESETS: {
        /* only a move to another kit loads one: at an end stop the playing kit and its edits stay */
        uint32_t k = kk_clamp((int32_t)kb.kit_no + arg, 0, (int32_t)KB_N_KITS - 1);
        if (k != kb.kit_no) load_kit(k);
        break;
    }
    default: break;
    }
}
static void ui(uint32_t ev, int32_t arg)
{
    switch (HB_EV_KIND(ev)) {
    case HB_EV_KEY_DOWN: key_down(HB_EV_ID(ev), arg); break;
    case HB_EV_BTN_DOWN: button(HB_EV_ID(ev)); break;
    case HB_EV_ENC: encoder(HB_EV_ID(ev), arg); break;
    default: break;
    }
}

static void set_led(uint32_t id, uint32_t on)
{
    if (shown[id] == on) return;
    shown[id] = (uint8_t)on;
    H->led(id, on);
}
/* the spec's panel, by docs/panel.md: what can be pressed glows, what is on is lit; pos is the playhead */
static void leds(uint32_t pos)
{
    uint32_t i, on = kb.pat.on[sel], acc = accent_on ? kb.pat.acc[sel] : 0u;
    set_led(HB_BTN_PLAY, kb.running ? 1u : 2u);
    set_led(HB_BTN_ENV, accent_on ? 1u : 2u);
    set_led(HB_BTN_FX, sel == KB_COW ? 0u : kb.kit.v[sel].mode ? 1u : 2u);
    for (i = 0; i < N_BLACK; i++) set_led(HB_LED_KEY(BLACK_KEY[i]), BLACK_INS[i] == sel ? 1u : 2u);
    for (i = 0; i < KB_STEPS; i++)
        set_led(HB_LED_KEY(STEP_KEY[i]), i == pos || (acc >> i & 1u) ? 1u : on >> i & 1u ? 2u : 0u);
}
/* the selected voice's steps in a row (red, an accented one white, the unset ones dim and each beat's first a little
 * brighter), a bar under the playhead; only the boxes that changed */
static void draw_steps(uint32_t pos)
{
    uint32_t i, on = kb.pat.on[sel], acc = kb.pat.acc[sel];
    for (i = 0; i < KB_STEPS; i++) {
        uint32_t c = !(on >> i & 1u) ? 0u : acc >> i & 1u ? 2u : 1u, st = c | (i == pos ? 4u : 0u);
        int32_t x = 9 + (int32_t)i * 14;
        if (drawn_step[i] == st) continue;
        drawn_step[i] = (uint8_t)st;
        H->fill(x, 138, 12, 14, c == 2u ? KK_WHITE : c ? KK_RED : (i & 3u) == 0 ? HB_RGB(80, 80, 88) : KK_DIM);
        H->fill(x, 154, 12, 3, i == pos ? KK_WHITE : KK_BLACK);
    }
}
static void draw_status(void)
{
    uint32_t run = kb.running, st = kb.bpm | run << 8 | accent_on << 9;
    if (st == drawn_status) return;
    {
        char t[12];
        kk_put_s(kk_put_u(t, kb.bpm), " BPM");
        H->text(9, 162, 70, 0, t, KK_WHITE, 0);
        H->text(80, 162, 80, 0, run ? "RUNNING" : "STOPPED", run ? KK_RED : KK_GREY, 1);
        H->text(161, 162, 70, 0, accent_on ? "ACCENT" : "", KK_WHITE, 2);
    }
    if (drawn_status == ~0u || (st ^ drawn_status) >> 8) kk_keys(H, 184, 240, KEYS, N_KEYS, run | accent_on << 1);
    drawn_status = st;
}
static void draw(uint32_t full)
{
    const kb_vpar_t *p = &kb.kit.v[sel];
    uint32_t k, pos = kb.play_pos;              /* once: render() may move it between two reads */
    if (full) {
        H->fill(0, 0, 240, 240, KK_BLACK);
        drawn_sel = drawn_mode = drawn_kit = drawn_status = ~0u;
        for (k = 0; k < KB_STEPS; k++) drawn_step[k] = 0xFF;
        screen_dirty = 1;
    }
    if (screen_dirty) {
        if (drawn_sel != sel || drawn_mode != p->mode || drawn_kit != kb.kit_no) {
            char t[24], *q = kk_put_s(t, VNAME[sel]);
            kk_put_s(q, sel == KB_COW ? "" : p->mode ? "  909" : "  808");
            kk_head(H, "KITBOX", kb.kit.name, "", t);
            for (k = 0; k < 4u; k++) drawn_vals[k] = ~0u;
            drawn_sel = sel;
            drawn_mode = p->mode;
            drawn_kit = kb.kit_no;
        }
        kk_params(H, VOICE, (const uint8_t *)p, drawn_vals, 64);
        screen_dirty = 0;
    }
    draw_steps(pos);
    draw_status();
    leds(pos);
}

static int init(const hb_host_t *h)
{
    uint32_t i;
    H = h;
    kb_init(&kb);
    sel = KB_KICK;
    accent_on = 0;
    for (i = 0; i < sizeof shown; i++) shown[i] = 0;
    for (i = 0; i < KB_STEPS; i++) drawn_step[i] = 0xFF;
    drawn_sel = drawn_mode = drawn_kit = drawn_status = ~0u;
    screen_dirty = 1;
    H->log("kitbox: ready");
    return 0;
}
static void release(void)
{
    uint32_t i;
    kb_run(&kb, 0);
    kb_stop_all(&kb);
    for (i = 0; i < sizeof shown; i++) if (shown[i]) { H->led(i, 0); shown[i] = 0; }
}

HB_DESC = {HB_ABI, "KITBOX", init, release, note, cc, render, ui, draw, 0, 0, HB_F_SCREEN | HB_F_PANEL, midi};
