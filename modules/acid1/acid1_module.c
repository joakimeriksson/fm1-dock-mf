/* SPDX-License-Identifier: GPL-3.0-only */
/* ACID1: a TB-303-style bass line voice (dsp/acid_voice.c: the ATEK303 voice, Open303 with ATEK's oscillator, diode
 * ladder and analog extras) as a fm1-dock module. One voice, last-note priority: a note played while another is held
 * slides to it without a new attack; letting go goes back to the newest note still held. Velocity >= 100 is accented.
 *   KNOB1..4     CUTOFF, RESO, ENV MOD, DECAY
 *   SELECT       ACCENT      ALGORITHM  TUNING (+-12 semitones)      PRESETS  SLIDE (EDIT held: EXTRAS)
 *   FX           SAW / SQUARE                                         ARP      all notes off
 *   MIDI CC      3 tuning, 5 slide time, 70 wave, 71 resonance, 72 decay, 74 cutoff, 75 env mod, 76 accent,
 *                77 extras (drift, DAC error, OTA and output saturation; 0 off), 64 sustain, 120 / 123 all off
 * The main loop (note, cc, ui) only queues events; render() takes them, so the voice is touched in the audio
 * interrupt alone. */
#include "hb_module.h"
#include "acid_voice.h"

#define SR 44117.647f                           /* 24 MHz / 544 */
#define BLOCK 256u
#define OUT_GAIN 8192.0f                     /* the voice's about -1..1 to Q15 */
#define SET_MAGIC 0x31444341u                   /* "ACD1" */
#define C_ACC HB_RGB(255, 200, 40)
#define C_WHITE 0xFFFFu
#define C_GREY HB_RGB(110, 110, 110)
#define C_DIM HB_RGB(50, 50, 50)
#define C_BLACK 0u

enum { CTL_CUTOFF, CTL_RESO, CTL_ENVMOD, CTL_DECAY, CTL_ACCENT, CTL_TUNING, CTL_SLIDE, CTL_EXTRAS, CTL_WAVE, N_CTL };
static const uint8_t CTL_CC[N_CTL] = {74, 71, 75, 72, 76, 3, 5, 77, 70};
static const uint8_t CTL_PARAM[N_CTL] = {AC_CUTOFF, AC_RESONANCE, AC_ENVMOD, AC_DECAY, AC_ACCENT, AC_TUNING, AC_SLIDE,
                                         AC_EXTRAS, AC_WAVE};
static const uint8_t CTL_DEF[N_CTL] = {44, 64, 64, 51, 64, 64, 64, 64, 0};
static const char *const CTL_NAME[N_CTL] = {"CUTOFF", "RESO", "ENV MOD", "DECAY", "ACCENT", "TUNE", "SLIDE", "EXTRAS",
                                            "WAVE"};

static const hb_host_t *H;
static struct { uint32_t magic; uint8_t v[N_CTL]; uint8_t pad[3]; } set;
static uint32_t dirty, t_save, edit_held;
static uint8_t drawn[N_CTL];
static uint32_t drawn_ok, drawn_note = ~0u;

/* ---------------------------------------------------------------- the event ring: main loop -> render --- */
enum { EV_ON = 1, EV_OFF, EV_CTL, EV_PEDAL, EV_ALLOFF };
#define RING 64u
static volatile uint32_t ring[RING];
static volatile uint32_t r_head;                /* written by the main loop only */
static volatile uint32_t r_tail;                /* written by render() only */
static void post(uint32_t kind, uint32_t a, uint32_t b)
{
    uint32_t h = r_head;
    if (h - r_tail >= RING)
        return;                                 /* full: dropped */
    ring[h & (RING - 1u)] = kind << 16 | (a & 0xFFu) << 8 | (b & 0xFFu);
    r_head = h + 1u;                            /* the entry first, then the index */
}

/* ---------------------------------------------------------------- the audio interrupt's side --- */
static ac_voice_t voice;
static float mono[BLOCK];
#define STACK 16
static struct { uint8_t note, acc, sus; } stk[STACK];
static int n_stk, cur_note = -1, pedal;
static volatile uint32_t playing;               /* the note sounding + 1 (0: none), for the screen */

static void stk_remove(int i)
{
    for (; i < n_stk - 1; i++)
        stk[i] = stk[i + 1];
    n_stk--;
}
static int stk_find(uint32_t note)
{
    int i;
    for (i = 0; i < n_stk; i++)
        if (stk[i].note == note)
            return i;
    return -1;
}
static void restack(void)                       /* the voice follows the newest note held */
{
    if (!n_stk) {
        if (cur_note >= 0)
            ac_gate(&voice, 0, cur_note, 0, 0);
        cur_note = -1;
    } else {
        int top = stk[n_stk - 1].note;
        if (top != cur_note)                    /* gate up: a new note; already up: a slide (no retrigger) */
            ac_gate(&voice, 1, top, stk[n_stk - 1].acc, 0);
        cur_note = top;
    }
    playing = (uint32_t)(cur_note + 1);
}
static void take(uint32_t e)
{
    uint32_t kind = e >> 16, a = e >> 8 & 0xFFu, b = e & 0xFFu;
    int i;
    switch (kind) {
    case EV_ON:
        if ((i = stk_find(a)) >= 0)
            stk_remove(i);
        if (n_stk == STACK)
            stk_remove(0);                      /* full: the oldest goes */
        stk[n_stk].note = (uint8_t)a;
        stk[n_stk].acc = b >= 100u;             /* the accent: velocity 100 and up */
        stk[n_stk].sus = 0;
        n_stk++;
        restack();
        break;
    case EV_OFF:
        if ((i = stk_find(a)) >= 0) {
            if (pedal)
                stk[i].sus = 1;
            else
                stk_remove(i);
        }
        restack();
        break;
    case EV_PEDAL:
        pedal = b >= 64u;
        if (!pedal) {
            for (i = n_stk - 1; i >= 0; i--)
                if (stk[i].sus)
                    stk_remove(i);
            restack();
        }
        break;
    case EV_ALLOFF:
        n_stk = 0;
        restack();
        break;
    case EV_CTL:
        if (a < N_CTL)
            ac_set(&voice, CTL_PARAM[a], (float)b * (1.0f / 127.0f));
#ifdef AC_PROBE
        else if (a == 0xFFu)
            voice.probe = (int)b;
#endif
        break;
    default:
        break;
    }
}
static void render(int32_t *out, uint32_t n)
{
    uint32_t t = r_tail, i;
    while (t != r_head) {
        take(ring[t & (RING - 1u)]);
        t++;
        r_tail = t;
    }
    while (n) {
        uint32_t m = n > BLOCK ? BLOCK : n;
        ac_render(&voice, mono, m);
        for (i = 0; i < m; i++) {
            float q = mono[i] * OUT_GAIN;
            int32_t s;
            if (!(q == q))                      /* NaN */
                q = 0.0f;
            q = q > 32767.0f ? 32767.0f : q < -32767.0f ? -32767.0f : q;
            s = (int32_t)q;
            out[0] += s;
            out[1] += s;
            out += 2;
        }
        n -= m;
    }
}

/* ---------------------------------------------------------------- the main loop's side --- */
static void set_ctl(uint32_t k, int32_t val)
{
    if (val < 0) val = 0;
    if (val > 127) val = 127;
    set.v[k] = (uint8_t)val;
    post(EV_CTL, k, (uint32_t)val);
    dirty = 1;
    t_save = H->ms();
}
static void note(uint32_t ch, uint32_t key, uint32_t vel)
{
    (void)ch;
    if (key > 127u)
        return;
    if (vel)
        post(EV_ON, key, vel);
    else
        post(EV_OFF, key, 0);
}
static void cc(uint32_t ch, uint32_t num, uint32_t val)
{
    uint32_t k;
    (void)ch;
    if (num == 64u) { post(EV_PEDAL, 0, val); return; }
    if (num == 120u || num == 123u) { post(EV_ALLOFF, 0, 0); return; }
#ifdef AC_PROBE
    if (num == 119u) { post(EV_CTL, 0xFFu, val); return; }   /* measurement builds only: the voice's probe */
#endif
    for (k = 0; k < N_CTL; k++)
        if (CTL_CC[k] == num) {
            set_ctl(k, (int32_t)val);
            return;
        }
}

static void ui(uint32_t ev, int32_t arg)
{
    uint32_t id = HB_EV_ID(ev);
    switch (HB_EV_KIND(ev)) {
    case HB_EV_ENC:
        switch (id) {
        case HB_ENC_KNOB1: set_ctl(CTL_CUTOFF, set.v[CTL_CUTOFF] + 2 * arg); break;
        case HB_ENC_KNOB2: set_ctl(CTL_RESO, set.v[CTL_RESO] + 2 * arg); break;
        case HB_ENC_KNOB3: set_ctl(CTL_ENVMOD, set.v[CTL_ENVMOD] + 2 * arg); break;
        case HB_ENC_KNOB4: set_ctl(CTL_DECAY, set.v[CTL_DECAY] + 2 * arg); break;
        case HB_ENC_SELECT: set_ctl(CTL_ACCENT, set.v[CTL_ACCENT] + 4 * arg); break;
        case HB_ENC_ALGORITHM: set_ctl(CTL_TUNING, set.v[CTL_TUNING] + arg); break;
        case HB_ENC_PRESETS:
            if (edit_held) set_ctl(CTL_EXTRAS, set.v[CTL_EXTRAS] + 4 * arg);
            else set_ctl(CTL_SLIDE, set.v[CTL_SLIDE] + 4 * arg);
            break;
        default: break;
        }
        return;
    case HB_EV_BTN_DOWN:
        if (id == HB_BTN_FX) set_ctl(CTL_WAVE, set.v[CTL_WAVE] >= 64u ? 0 : 127);
        else if (id == HB_BTN_EDIT) edit_held = 1;
        else if (id == HB_BTN_ARP) post(EV_ALLOFF, 0, 0);
        return;
    case HB_EV_BTN_UP:
        if (id == HB_BTN_EDIT) edit_held = 0;
        return;
    default: return;
    }
}

static char *put_s(char *p, const char *s) { while (*s) *p++ = *s++; *p = 0; return p; }
static char *put_i(char *p, int32_t v)
{
    uint32_t u;
    if (v < 0) { *p++ = '-'; v = -v; }
    u = (uint32_t)v;
    if (u >= 100u) *p++ = (char)('0' + u / 100u % 10u);
    if (u >= 10u) *p++ = (char)('0' + u / 10u % 10u);
    *p++ = (char)('0' + u % 10u);
    *p = 0;
    return p;
}
static int32_t tune_st(uint32_t v)              /* the tuning as the voice has it, rounded to a semitone */
{
    int32_t x = (int32_t)v - 64;
    return x < 0 ? (x * 12 - 32) / 64 : (x * 12 + 31) / 63;
}
static void draw_ctl(uint32_t k)
{
    static const int32_t X[4] = {4, 63, 122, 181};
    int32_t x = X[k & 3u], y = k < 4u ? 56 : 128;
    uint32_t v = set.v[k];
    char t[12], *q = t;
    H->fill(x, y, 56, 64, C_BLACK);
    H->text(x, y, 56, 0, CTL_NAME[k], C_GREY, 1);
    if (k == CTL_TUNING) {
        int32_t st = tune_st(v);
        if (st > 0) *q++ = '+';
        q = put_i(q, st);
        put_s(q, " ST");
    } else if (k == CTL_EXTRAS && !v)
        put_s(t, "OFF");
    else
        put_i(t, (int32_t)v);
    H->text(x, y + 22, 56, 0, t, C_WHITE, 1);
    H->fill(x + 2, y + 46, 52, 6, C_DIM);
    H->fill(x + 2, y + 46, (int32_t)(v * 52u / 127u), 6, C_ACC);
}
static void draw(uint32_t full)
{
    static const char *const NN[12] = {"C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"};
    uint32_t k, pl = playing;
    if (full || !drawn_ok) {
        H->fill(0, 0, 240, 240, C_BLACK);
        H->text(6, 4, 120, 0, "ACID1", C_ACC, 0);
        H->fill(0, 48, 240, 2, C_ACC);
        H->text(4, 216, 232, 0, "FX WAVE  EDIT+PRESETS EXTRAS", C_DIM, 1);
        for (k = 0; k < N_CTL; k++)
            drawn[k] = (uint8_t)~set.v[k];
        drawn_note = ~0u;
        drawn_ok = 1;
    }
    for (k = 0; k < CTL_WAVE; k++)
        if (drawn[k] != set.v[k]) {
            draw_ctl(k);
            drawn[k] = set.v[k];
        }
    if (drawn[CTL_WAVE] != set.v[CTL_WAVE]) {
        H->text(120, 4, 116, 0, set.v[CTL_WAVE] >= 64u ? "SQUARE" : "SAW", C_WHITE, 0);
        drawn[CTL_WAVE] = set.v[CTL_WAVE];
    }
    if (pl != drawn_note) {
        char t[8], *q;
        H->fill(0, 196, 240, 18, C_BLACK);
        if (pl) {
            q = put_s(t, NN[(pl - 1u) % 12u]);
            put_i(q, (int32_t)((pl - 1u) / 12u) - 1);
            H->text(4, 196, 120, 0, t, C_ACC, 1);
        }
        drawn_note = pl;
    }
    if (dirty && !pl && H->ms() - t_save > 2000u) {   /* saved when silent */
        set.magic = SET_MAGIC;
        H->save(&set, sizeof set);
        dirty = 0;
    }
    H->led(HB_BTN_FX, set.v[CTL_WAVE] >= 64u);
}

static int init(const hb_host_t *h)
{
    uint32_t k;
    H = h;
    r_head = r_tail = 0;
    n_stk = 0;
    cur_note = -1;
    pedal = 0;
    playing = 0;
    ac_init(&voice, SR);
    if (H->load(&set, sizeof set) || set.magic != SET_MAGIC) {
        set.magic = SET_MAGIC;
        for (k = 0; k < N_CTL; k++)
            set.v[k] = CTL_DEF[k];
    }
    for (k = 0; k < N_CTL; k++) {
        if (set.v[k] > 127u)
            set.v[k] = CTL_DEF[k];
        post(EV_CTL, k, set.v[k]);
    }
    dirty = 0;
    edit_held = 0;
    drawn_ok = 0;
    H->log("acid1: TB-303-style bass (ATEK303 voice, Open303)");
    return 0;
}
static void release(void) { post(EV_ALLOFF, 0, 0); }

HB_DESC = {HB_ABI, "ACID1", init, release, note, cc, render, ui, draw, 0, 0, HB_F_SCREEN, 0};
