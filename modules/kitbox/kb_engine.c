/* SPDX-License-Identifier: GPL-3.0-only */
/* The KITBOX engine (kb_engine.h).
 *
 * Adapted from fm1-dock's modules/robodrums/rd_engine.c (GPL-3.0-only, fm1-dock): expo(), the strike requests
 * taken at the top of render(), the shared noise, the Chamberlin SVF and the output stage. The voices are new,
 * written from the published analyses named in kb_engine.h; the constants they give are cited beside them. */
#include "kb_engine.h"

#ifndef KB_HOT
#define KB_HOT
#endif

/* the slot each instrument plays in (the hats share one: a closed hat chokes an open one) */
static const uint8_t SLOT[KB_INSTR] = {KB_S_KICK, KB_S_RIM, KB_S_SNARE, KB_S_CLAP, KB_S_LT, KB_S_MT, KB_S_HT,
                                       KB_S_HAT, KB_S_HAT, KB_S_CYM, KB_S_COW};
/* where each slot sits (left 0 .. right 100) */
static const uint8_t PAN[KB_SLOTS] = {50, 42, 50, 44, 38, 50, 62, 60, 66, 56};
/* each slot's gain for its 808 and its 909 way, Q16: the levels set by measurement (build/progress.md) */
static const int32_t VG[KB_SLOTS][2] = {
    {37000, 33500},                             /* kick */
    {Q16, Q16},                                 /* rim (milestone 2) */
    {33000, 30700},                             /* snare */
    {44000, 40000},                             /* clap */
    {Q16, Q16}, {Q16, Q16}, {Q16, Q16},         /* toms (milestone 2) */
    {160000, 110000},                           /* hats */
    {Q16, Q16}, {Q16, Q16},                     /* cymbal, cowbell (milestone 2) */
};
/* the six squares of the 808's metal voices, Hz Q16: 205.3, 304.4, 369.6, 522.7, 540, 800 Hz
 * (Werner et al., ICMC 2014; Reid, Synth Secrets 2002) */
static const int32_t METAL_HZ[6] = {13454541, 19949158, 24222106, 34255667, 35389440, 52428800};

void kb_default_kit(kb_kit_t *k)
{
    uint32_t i;
    static const char nm[12] = "KITBOX";
    for (i = 0; i < KB_INSTR; i++) {
        k->v[i].tune = 50; k->v[i].decay = 50; k->v[i].tone = 50; k->v[i].level = 80; k->v[i].mode = 0;
    }
    k->v[KB_SNARE].mode = 1;                    /* the spec's defaults: the kick 808, the snare and hats 909 */
    k->v[KB_CH].mode = 1;
    k->v[KB_OH].mode = 1;
    k->volume = 100;
    for (i = 0; i < 12u; i++) k->name[i] = nm[i];
}

void kb_init(kb_t *d)
{
    uint32_t i, *w = (uint32_t *)d;
    for (i = 0; i < sizeof *d / 4; i++) w[i] = 0;
    kb_default_kit(&d->kit);
    d->ch_vol = Q16;
    d->seed = 0x6B1D2F3Au;
    for (i = 0; i < 6u; i++) { d->minc[i] = kk_inc(METAL_HZ[i]); d->mph[i] = i * 0x2A000000u; }
}

void kb_hit(kb_t *d, uint32_t instr, uint32_t vel)
{
    if (instr >= KB_INSTR || !(KB_BUILT >> instr & 1u) || !vel) return;
    d->trig_vel[instr] = (uint8_t)(vel > 127u ? 127u : vel);
    d->trig_req[instr]++;
}
void kb_stop_all(kb_t *d) { d->stop_req++; }

uint32_t kb_sounding(const kb_t *d)
{
    uint32_t s, b = 0;
    for (s = 0; s < KB_SLOTS; s++) if (d->vo[s].active) b |= 1u << d->vo[s].instr;
    return b;
}

/* a value 0..100 across lo..hi, exponentially (pitch, time): robodrums' */
static int32_t expo(uint32_t lo, uint32_t hi, uint32_t v)
{
    uint32_t r = lo, k;
    int32_t oct_q16 = 0;
    if (!lo || hi <= lo) return (int32_t)lo;
    for (k = 0; k < 16u && (r << 1) <= hi; k++) { r <<= 1; oct_q16 += Q16; }
    oct_q16 += (int32_t)(((hi - r) << 16) / r);
    return KK_MUL((int32_t)lo << 8, kk_exp2(KK_MUL(oct_q16, (int32_t)v * 655, 16)), 16) >> 8;
}
/* a decay a sample, Q30, that falls 60 dB in t60 ms */
static int32_t kdec(int32_t t60_ms) { return Q30 - kk_k_of_ms(t60_ms * Q16 / 7); }
/* a decay a sample with a time constant of tau (ms Q16) */
static int32_t ktau(int32_t tau_q16) { return Q30 - kk_k_of_ms(tau_q16); }
/* a one-pole low-pass's coefficient for a cut-off in Hz: 1 - e^(-2 pi fc / fs), Q30 */
static int32_t lp_k(int32_t hz) { return Q30 - (kk_exp2(-(hz * 1347 / 100)) << 14); }
/* an increment's bend for a pitch semis_q16 above it */
static int32_t bend_of(uint32_t inc, int32_t semis_q16) { return KK_MUL((int32_t)inc, kk_exp2(semis_q16 / 12) - Q16, 16); }
/* the SVF's coefficient for a frequency in Hz (robodrums' 2 pi / 88200 in Q30), capped below instability */
static int32_t svf_f(int32_t hz)
{
    int32_t f = hz * 76491;
    return f > (int32_t)(Q30 / 10 * 9) ? (int32_t)(Q30 / 10 * 9) : f;
}

static void strike(kb_t *d, uint32_t ins, uint32_t vel)
{
    kb_voice_t *v = &d->vo[SLOT[ins]];
    const kb_vpar_t *p = &d->kit.v[ins];
    uint32_t m = p->mode != 0;
    int32_t hz;
    v->instr = (uint8_t)ins;
    v->mode = (uint8_t)m;
    v->vg = (int32_t)vel * (Q16 / 127);
    v->namp = 0; v->amp2 = 0; v->click = 0; v->nb = 0;
    switch (ins) {
    case KB_KICK:
        if (!m) {
            /* 808: the bridged-T pinged, a sine whose pitch settles in its first few ms (Werner, Abel, Smith,
             * DAFx-14): 40-80 Hz, 57 at the default; +3 semitones falling with a 4 ms time constant, then a tone
             * low-pass (2-8 kHz) that takes the edge off the click */
            hz = expo(40, 80, p->tune);
            v->inc0 = kk_inc(hz * Q16);
            v->bend = bend_of(v->inc0, 3 * Q16);
            v->k_bend = ktau(4 * Q16);
            v->k_amp = kdec(expo(150, 1500, p->decay));
            v->click = (int32_t)p->tone * (Q20 / 400);
            v->k_lp = lp_k(expo(2000, 8000, p->tone));
        } else {
            /* 909: a sine swept down from 4x (24 semitones) with a 30 ms time constant, a click (an impulse and
             * a 2 ms noise burst, TONE), driven (Reid, Synth Secrets 2002, on the 909 kick) */
            hz = expo(42, 70, p->tune);
            v->inc0 = kk_inc(hz * Q16);
            v->bend = (int32_t)v->inc0 * 3;
            v->k_bend = ktau(30 * Q16);
            v->k_amp = kdec(expo(200, 1500, p->decay));
            v->click = (int32_t)p->tone * (Q20 / 250);
            v->namp = (int32_t)p->tone * (Q30 / 160);
            v->k_namp = ktau(Q16 * 7 / 10);
        }
        v->amp = Q30;
        v->ph = 0;
        v->lp = 0;
        break;
    case KB_SNARE:
        if (!m) {
            /* 808: two resonators near 238 and 476 Hz (Reid, Synth Secrets 2002), the second weaker and
             * shorter, and noise high-passed at 2 kHz; TONE is SNAPPY, the noise's level */
            hz = expo(180, 320, p->tune);
            v->inc0 = kk_inc(hz * Q16);
            v->inc2 = v->inc0 * 2u;
            v->bend = bend_of(v->inc0, Q16);
            v->k_bend = ktau(3 * Q16);
            v->amp = Q30 / 10 * 6;
            v->amp2 = Q30 / 10 * 3;
            v->k_amp = kdec(expo(80, 400, p->decay));
            v->k_amp2 = kdec(expo(80, 400, p->decay) * 6 / 10);
            v->namp = (15 + (int32_t)p->tone * 85 / 100) * (Q30 / 160);
            v->k_namp = kdec(expo(100, 450, p->decay));
            v->ff = svf_f(2000);
        } else {
            /* 909: the resonators lower (about 180 and 330 Hz) with a 2-semitone bend, the noise brighter
             * (high-passed at 3.5 kHz) and louder */
            hz = expo(150, 230, p->tune);
            v->inc0 = kk_inc(hz * Q16);
            v->inc2 = (uint32_t)KK_MUL((int32_t)v->inc0, 116654, 16);   /* x 1.78 */
            v->bend = bend_of(v->inc0, 2 * Q16);
            v->k_bend = ktau(10 * Q16);
            v->amp = Q30 / 20 * 11;
            v->amp2 = Q30 / 20 * 7;
            v->k_amp = kdec(expo(70, 300, p->decay));
            v->k_amp2 = kdec(expo(70, 300, p->decay) / 2);
            v->namp = (20 + (int32_t)p->tone * 80 / 100) * (Q30 / 130);
            v->k_namp = kdec(expo(120, 500, p->decay));
            v->ff = svf_f(3500);
        }
        v->fd = Q16 * 6 / 5;
        v->ph = v->ph2 = 0;
        v->f.lp = v->f.bp = 0;
        break;
    case KB_CLAP:
        /* band-passed noise (about 1 kHz, TONE 0.7-1.5 kHz; 909 a fifth of it higher) struck 4 times 10 ms
         * apart, each falling in 3-4 ms, the last into a tail of 100-200 ms (DECAY; to -43 dB) (Reid, Synth
         * Secrets 2002, on the 808 / 909 clap) */
        hz = expo(700, 1500, p->tone);
        if (m) hz = hz * 6 / 5;
        v->ff = svf_f(hz);
        v->fd = Q16 * 7 / 10;
        v->namp = v->nlev = Q30;
        v->k_namp = ktau(Q16);
        v->k_tail = ktau(expo(100, 200, p->decay) * (Q16 / 5));
        v->nb = 3;
        v->bursts = 441;
        v->f.lp = v->f.bp = 0;
        break;
    case KB_CH:
    case KB_OH:
        /* the six squares summed (and on 909 their pairs ring-modulated, a breath of noise), band-passed at
         * 6.5-9.5 kHz (TUNE; 909 1.5 kHz higher, less damped: brighter), a one-pole high-pass at 4 kHz, the
         * level after them (the 808's VCA). The closed hat replaces the open one's level: the choke. Its decay
         * stays under 240 ms to -60 dB even at full DECAY */
        hz = expo(6500, 9500, p->tune) + (m ? 1500 : 0);
        v->ff = svf_f(hz);
        v->fd = (130 - (int32_t)p->tone * 6 / 10) * (Q16 / 100);
        if (m) v->fd = v->fd * 7 / 10;
        v->k_lp = lp_k(4000);
        v->amp = Q30;
        v->k_amp = ins == KB_CH ? kdec(expo(50, 240, p->decay)) : kdec(expo(400, 2400, p->decay));
        break;
    default: return;
    }
    v->active = 1;
}

KB_HOT void kb_render(kb_t *d, int32_t *out, uint32_t n)
{
    uint32_t i, k;
    int32_t gl[KB_SLOTS], gr[KB_SLOTS], vol = KK_MUL((int32_t)d->kit.volume * 655, d->ch_vol, 16);
    if (d->stop_req != d->stop_done) {
        d->stop_done = d->stop_req;
        for (k = 0; k < KB_SLOTS; k++) {
            kb_voice_t *v = &d->vo[k];
            v->active = 0; v->amp = v->amp2 = v->namp = v->click = 0; v->nb = 0;
        }
    }
    for (k = 0; k < KB_INSTR; k++)
        if (d->trig_req[k] != d->trig_done[k]) { d->trig_done[k] = d->trig_req[k]; strike(d, k, d->trig_vel[k]); }
    for (k = 0; k < KB_SLOTS; k++) {            /* where each sits, its level and its velocity */
        const kb_voice_t *v = &d->vo[k];
        int32_t g, pan = PAN[k];
        if (!v->active) { gl[k] = gr[k] = 0; continue; }
        g = KK_MUL((int32_t)d->kit.v[v->instr].level * 655, VG[k][v->mode], 16);
        g = KK_MUL(g, v->vg, 16);
        gl[k] = pan <= 50 ? g : KK_MUL(g, (100 - pan) * (Q16 / 50), 16);
        gr[k] = pan >= 50 ? g : KK_MUL(g, pan * (Q16 / 50), 16);
    }
    for (i = 0; i < n; i++) {
        int32_t l = 0, r = 0, nz = kk_noise(&d->seed), metal = 0;
        kb_voice_t *v;
        if (d->vo[KB_S_HAT].active) {           /* the metal bank, only while a metal voice sounds */
            uint32_t b = 0, j;
            int32_t sum = 0;
            for (j = 0; j < 6u; j++) { d->mph[j] += d->minc[j]; b |= (d->mph[j] >> 31) << j; }
            for (j = 0; j < 6u; j++) sum += (int32_t)((b >> j & 1u) << 1) - 1;
            if (d->vo[KB_S_HAT].mode) {
                uint32_t x = (b ^ (b >> 1)) & 0x15u;    /* the pairs 0-1, 2-3, 4-5 ring-modulated */
                for (j = 0; j < 6u; j += 2u) sum += (int32_t)((x >> j & 1u) << 1) - 1;
                metal = sum * (Q20 / 12) + nz / 5;
            } else metal = sum * (Q20 / 8);
        }
        for (k = 0; k < KB_SLOTS; k++) {
            int32_t s = 0;
            v = &d->vo[k];
            if (!v->active) continue;
            switch (k) {
            case KB_S_KICK:
                s = KK_MUL(kk_sin(v->ph), v->amp, 30);
                v->ph += v->inc0 + (uint32_t)v->bend;
                v->bend = KK_MUL(v->bend, v->k_bend, 30);
                v->amp = KK_MUL(v->amp, v->k_amp, 30);
                if (v->mode) {
                    s = kk_tanh(s * 2);
                    if (v->namp) {
                        s += KK_MUL(nz, v->namp, 30);
                        v->namp = KK_MUL(v->namp, v->k_namp, 30);
                        if (v->namp < 4096) v->namp = 0;
                    }
                }
                if (v->click) {
                    s += v->click;
                    v->click = KK_MUL(v->click, 1006632960, 30);
                    if (v->click < 64 && v->click > -64) v->click = 0;
                }
                if (!v->mode) s = kk_lp1(&v->lp, s, v->k_lp);
                if (v->amp < 4096) { v->amp = 0; if (!v->click && !v->namp) v->active = 0; }
                break;
            case KB_S_SNARE: {
                int32_t x;
                if (v->amp) {
                    s = KK_MUL(kk_sin(v->ph), v->amp, 30);
                    v->ph += v->inc0 + (uint32_t)v->bend;
                    v->amp = KK_MUL(v->amp, v->k_amp, 30);
                    if (v->amp < 4096) v->amp = 0;
                }
                if (v->amp2) {
                    s += KK_MUL(kk_sin(v->ph2), v->amp2, 30);
                    v->ph2 += v->inc2 + (uint32_t)v->bend * 2u;
                    v->amp2 = KK_MUL(v->amp2, v->k_amp2, 30);
                    if (v->amp2 < 4096) v->amp2 = 0;
                }
                v->bend = KK_MUL(v->bend, v->k_bend, 30);
                if (v->namp) {
                    x = KK_MUL(nz, v->namp, 30);
                    kk_svf_run(&v->f, x, v->ff, v->fd);
                    s += x - v->f.lp - KK_MUL(v->f.bp, v->fd, 16);   /* the high-pass */
                    v->namp = KK_MUL(v->namp, v->k_namp, 30);
                    if (v->namp < 4096) v->namp = 0;
                }
                if (!v->amp && !v->amp2 && !v->namp) v->active = 0;
                break;
            }
            case KB_S_CLAP:
                kk_svf_run(&v->f, KK_MUL(nz, v->namp, 30), v->ff, v->fd);
                s = KK_MUL(v->f.bp, v->fd, 16) * 2;
                v->namp = KK_MUL(v->namp, v->k_namp, 30);
                if (v->nb && --v->bursts == 0) {    /* the next strike; the last falls into the tail */
                    v->namp = v->nlev;
                    v->nb--;
                    v->bursts = 441;
                    if (!v->nb) v->k_namp = v->k_tail;
                }
                if (v->namp < 4096 && !v->nb) { v->namp = 0; v->active = 0; }
                break;
            case KB_S_HAT: {
                int32_t y;
                kk_svf_run(&v->f, metal, v->ff, v->fd);
                y = KK_MUL(v->f.bp, v->fd, 16);
                y -= kk_lp1(&v->lp, y, v->k_lp);
                s = KK_MUL(y, v->amp, 30);
                v->amp = KK_MUL(v->amp, v->k_amp, 30);
                if (v->amp < 4096) { v->amp = 0; v->active = 0; }
                break;
            }
            default: v->active = 0; break;
            }
            l += KK_MUL(s, gl[k], 16);
            r += KK_MUL(s, gr[k], 16);
        }
        l = kk_out(KK_MUL(l, vol, 16));
        r = kk_out(KK_MUL(r, vol, 16));
        out[2 * i] += l;
        out[2 * i + 1] += r;
    }
}
