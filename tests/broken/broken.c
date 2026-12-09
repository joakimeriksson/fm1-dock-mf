/* SPDX-License-Identifier: GPL-3.0-only */
/* A synth broken on purpose, one bug at a time (module.cfg's cflags pick it): tools/check_module.py must fail each,
 * naming the cause. The module factory's own test: tests/broken/expect.py.
 *   BUG_NAN       a level computed as inf * 0 at a note of velocity 100: NaN reaches the int it is mixed as
 *   BUG_OVERFLOW  the mix scaled by 64 and never clamped: far beyond full scale
 *   BUG_STUCK     note off ignored: the note never stops
 * and against a spec (each directory's spec.toml, level 5 of the check):
 *   BUG_OCTAVE    every note an octave up                       ([[accept]] kind = "pitch")
 *   BUG_QUIET     the mix 24 dB down                            ([[accept]] kind = "level")
 *   BUG_CARRY     24 dB down unless CC 7 is up: its spec sets CC 7 for one criterion and measures the level at the
 *                 default panel in the next, so only a check that carries one criterion's CCs into the next passes it
 *   BUG_RAM       a 48 KiB echo buffer                          ([budgets] ram_kib)
 *   BUG_FLASH     a 48 KiB constant table                       ([budgets] flash_kib)
 *   BUG_SLOW      work wasted in every block                    ([budgets] cpu_worst_pct, in fm1-emu)
 *   BUG_DRIFT     CC 80's repeat restarts a held note every 130 ms, not 120 ([[accept]] kind = "measure")
 * With no BUG_*, it is the control: in tune (equal temperament, A4 = 440 Hz), a triangle at about -15 dBFS for
 * velocity 100, and well inside every budget its spec sets. CC 80 at 64 or more is its repeat: a held note starts again
 * every STEP_MS (120 ms of the module's own time), from silence, as a sequencer's steps would; off by default. */
#include "hb_module.h"

static const hb_host_t *H;
#ifdef BUG_CARRY
static uint32_t loud;                               /* CC 7 at 64 or more: full level; the default panel: 24 dB down */
#endif
#define NV 4u
static struct { uint32_t inc, ph; int32_t gate, amp; uint8_t note; } voice[NV];
#ifdef BUG_NAN
static float level[NV];
#endif

/* phase increments of MIDI 120..131 at 24 MHz / 544 (2^32 * Hz / rate); lower octaves shift right */
static const uint32_t top[12] = {815037662u, 863502323u, 914848843u, 969248586u, 1026883106u, 1087944753u,
                                 1152637315u, 1221176696u, 1293791642u, 1370724496u, 1452232016u, 1538586225u};
#ifdef BUG_RAM
static int16_t echo[24576];                                 /* 48 KiB: 0.56 s, one repeat */
static uint32_t epos;
#endif
#ifdef BUG_FLASH
static const uint8_t bloat[48u * 1024u] = {1};              /* 48 KiB of constant data, nearly all zero */
#endif

#ifdef BUG_DRIFT
#define STEP_MS 130u
#else
#define STEP_MS 120u
#endif
#define STEP_Q16 ((int32_t)((uint64_t)STEP_MS * 24000000u * 65536u / 544000u))     /* a step in Q16 frames */
static uint32_t repeat_on;
static int32_t rep_left;                                    /* Q16 frames to the next restart */

static void restart(void)
{
    for (uint32_t v = 0; v < NV; v++) if (voice[v].gate) voice[v].amp = 0, voice[v].ph = 0;
}

static int32_t tri(uint32_t ph) { int32_t x = (int32_t)(ph >> 16) - 32768; return (x < 0 ? -x : x) * 2 - 32767; }

static void synth(int32_t *out, uint32_t n);

static void render(int32_t *out, uint32_t n)
{
    uint32_t done = 0;
    while (done < n) {                                      /* the block cut at each restart of the repeat */
        uint32_t len = n - done;
        if (repeat_on) {
            if (rep_left <= 0) { restart(); rep_left += STEP_Q16; continue; }
            uint32_t f = ((uint32_t)rep_left + 0xFFFFu) >> 16;
            if (f < len) len = f;
        }
        synth(out + 2u * done, len);
        if (repeat_on) rep_left -= (int32_t)(len << 16);
        done += len;
    }
}

static void synth(int32_t *out, uint32_t n)
{
#ifdef BUG_SLOW
    for (volatile uint32_t w = 0; w < SLOW_LOOPS; w++) {}  /* nothing, slowly */
#endif
    for (uint32_t v = 0; v < NV; v++) {
        if (!voice[v].amp && !voice[v].gate) continue;
        for (uint32_t i = 0; i < n; i++) {
            int32_t g = voice[v].gate, s;
            voice[v].amp += voice[v].amp < g ? 1 : voice[v].amp > g ? -1 : 0;
            voice[v].ph += voice[v].inc;
            s = (tri(voice[v].ph) * voice[v].amp) >> 15;
#ifdef BUG_NAN
            s = (int32_t)((float)s * level[v]);
#endif
#ifdef BUG_OVERFLOW
            s *= 64;
#endif
#ifdef BUG_QUIET
            s >>= 4;
#endif
#ifdef BUG_CARRY
            if (!loud) s >>= 4;
#endif
#ifdef BUG_FLASH
            s += bloat[voice[v].note];
#endif
            out[2u * i] += s;
            out[2u * i + 1u] += s;
        }
    }
#ifdef BUG_RAM
    for (uint32_t i = 0; i < n; i++) {
        int32_t d = echo[epos], x = out[2u * i];
        echo[epos] = (int16_t)(x > 32767 ? 32767 : x < -32768 ? -32768 : x);
        out[2u * i] += d >> 2;
        out[2u * i + 1u] += d >> 2;
        epos = epos + 1u < sizeof echo / sizeof echo[0] ? epos + 1u : 0u;
    }
#endif
}

static void note(uint32_t ch, uint32_t key, uint32_t vel)
{
    uint32_t v;
    (void)ch;
    if (key > 127u) return;
    if (!vel) {
#ifndef BUG_STUCK
        for (v = 0; v < NV; v++) if (voice[v].note == key) voice[v].gate = 0;
#endif
        return;
    }
    for (v = 0; v < NV - 1u && voice[v].gate; v++) {}
    voice[v].note = (uint8_t)key;
    voice[v].inc = top[key % 12u] >> (10u - key / 12u);
#ifdef BUG_OCTAVE
    voice[v].inc <<= 1;
#endif
    voice[v].gate = (int32_t)(vel * 60u);
#ifdef BUG_NAN
    {
        volatile float zero = (float)vel - 100.0f;          /* 0 at velocity 100 */
        level[v] = (1.0f / zero) * zero;                    /* inf * 0 = NaN */
    }
#endif
}

static void cc(uint32_t ch, uint32_t num, uint32_t val)
{
    (void)ch;
    (void)val;
    if (num == 123u) for (uint32_t v = 0; v < NV; v++) voice[v].gate = 0;    /* all notes off: right in every variant */
    if (num == 80u) { repeat_on = val >= 64u; rep_left = STEP_Q16; }
#ifdef BUG_CARRY
    if (num == 7u) loud = val >= 64u;
#endif
}
static void ui(uint32_t ev, int32_t arg) { (void)ev; (void)arg; }
static void draw(uint32_t full) { if (full) H->fill(0, HB_TOP, 240, 240 - HB_TOP, 0); }
static int init(const hb_host_t *h) { H = h; return 0; }
static void release(void)
{
    for (uint32_t v = 0; v < NV; v++) voice[v].gate = voice[v].amp = 0;
    repeat_on = 0;
#ifdef BUG_RAM
    for (uint32_t i = 0; i < sizeof echo / sizeof echo[0]; i++) echo[i] = 0;
#endif
}

HB_DESC = {HB_ABI, "BROKEN", init, release, note, cc, render, ui, draw, 0, 0, 0, 0};
