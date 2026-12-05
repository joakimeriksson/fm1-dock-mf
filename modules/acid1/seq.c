/* SPDX-License-Identifier: GPL-3.0-only */
/* ACID1's sequencer (seq.h): new code, written from the TB-303 Owner's Manual's description of its behaviour. */
#include "seq.h"

#define SR 44117.647f                   /* 24 MHz / 544 */
#define EXT_TIMEOUT 44118u              /* EXT: 1 s without a clock and it stops */

void seq_set_bpm(seq_t *s, uint32_t bpm)
{
    if (bpm < SEQ_BPM_MIN) bpm = SEQ_BPM_MIN;
    if (bpm > SEQ_BPM_MAX) bpm = SEQ_BPM_MAX;
    s->bpm = (uint8_t)bpm;
    /* a sixteenth: SR * 15 / bpm frames (5294.1 at 125 BPM), Q16; one word, for render() to read */
    s->step_q16 = (uint32_t)(SR * 15.0f / (float)bpm * 65536.0f);
}

void seq_clear(seq_t *s)
{
    uint32_t p, i;
    for (p = 0; p < SEQ_PATS; p++) {
        s->pat[p].len = SEQ_STEPS;
        for (i = 0; i < SEQ_STEPS; i++) {
            s->pat[p].pitch[i] = SEQ_PITCH(0, 1, 0, 0);
            s->pat[p].time[i] = SEQ_REST;
        }
    }
    s->next = s->cur = 0;
    s->src = SEQ_INT;
    seq_set_bpm(s, SEQ_BPM_DEF);
    s->running = s->kick = s->step = s->shown = 0;
    s->gate = s->note = s->off_pend = s->clk = s->pend = 0;
    s->transpose = 0;
    s->t_next = s->t_off = s->since = 0;
}

/* the demo: a line in C minor written for this module (not a transcription of a record or of Roland's patterns) */
void seq_demo(seq_pat_t *p)
{
    static const uint8_t PITCH[SEQ_STEPS] = {
        SEQ_PITCH(0, 1, 1, 0), SEQ_PITCH(0, 2, 0, 0), SEQ_PITCH(0, 1, 0, 1), SEQ_PITCH(3, 1, 0, 0),
        SEQ_PITCH(0, 1, 0, 0), SEQ_PITCH(0, 1, 1, 0), SEQ_PITCH(7, 1, 0, 1), SEQ_PITCH(10, 0, 0, 0),
        SEQ_PITCH(0, 1, 0, 0), SEQ_PITCH(0, 1, 0, 0), SEQ_PITCH(5, 2, 1, 0), SEQ_PITCH(3, 1, 0, 1),
        SEQ_PITCH(5, 1, 0, 0), SEQ_PITCH(0, 1, 0, 0), SEQ_PITCH(7, 1, 1, 0), SEQ_PITCH(0, 2, 0, 0)};
    static const uint8_t TIME[SEQ_STEPS] = {SEQ_NOTE, SEQ_NOTE, SEQ_NOTE, SEQ_NOTE, SEQ_REST, SEQ_NOTE, SEQ_NOTE,
                                            SEQ_NOTE, SEQ_NOTE, SEQ_TIE, SEQ_NOTE, SEQ_NOTE, SEQ_NOTE, SEQ_REST,
                                            SEQ_NOTE, SEQ_NOTE};
    uint32_t i;
    p->len = SEQ_STEPS;
    for (i = 0; i < SEQ_STEPS; i++) {
        p->pitch[i] = PITCH[i];
        p->time[i] = TIME[i];
    }
}

void seq_start(seq_t *s, int from_top)
{
    if (s->running && !from_top)
        return;                         /* Continue while playing: nothing */
    if (from_top)
        s->step = 0;
    s->cur = s->next;
    if (s->step >= s->pat[s->cur].len)
        s->step = 0;
    s->running = 1;
    s->kick = 1;                        /* seq_block drops a gate still up before the first step */
    s->clk = s->pend = 0;
    s->since = 0;
    s->t_next = 0;
    s->off_pend = 0;
}

void seq_stop(seq_t *s)
{
    s->running = 0;                     /* seq_block drops the gate at the next block's first frame */
    s->pend = 0;
    s->off_pend = 0;
    s->transpose = 0;
}

void seq_clock(seq_t *s)
{
    if (s->running && s->src == SEQ_EXT && s->pend < 32u)
        s->pend++;
}

static int put(seq_ev_t *ev, int k, int max, uint32_t off, int on, uint32_t note, uint32_t acc)
{
    if (k >= max)
        return k;
    ev[k].off = (uint16_t)off;
    ev[k].on = (uint8_t)on;
    ev[k].note = (uint8_t)note;
    ev[k].acc = (uint8_t)acc;
    return k + 1;
}

/* step `step` starts at frame off: its gate event, and whether the gate is held through its end */
static int do_step(seq_t *s, uint32_t off, seq_ev_t *ev, int k, int max, int *hold)
{
    const seq_pat_t *p = &s->pat[s->cur], *np = p;
    uint32_t i = s->step, len = p->len, ni;
    uint8_t pb, tm, ntm;
    if (len < 1u || len > SEQ_STEPS) len = SEQ_STEPS;
    if (i >= len) i = 0;
    pb = p->pitch[i];
    tm = p->time[i];
    ni = i + 1u;
    if (ni >= len) {                    /* the pattern's end: the one picked follows */
        ni = 0;
        np = &s->pat[s->next];
    }
    ntm = np->time[ni];
    s->shown = (uint8_t)i;
    s->step = (uint8_t)ni;
    if (!ni)
        s->cur = s->next;
    *hold = 0;
    if (tm == SEQ_REST) {
        if (s->gate)
            k = put(ev, k, max, off, 0, s->note, 0);
        s->gate = 0;
    } else if (tm == SEQ_TIE) {         /* the note sounding goes on */
        *hold = s->gate && ((pb & SEQ_SLIDE) || ntm == SEQ_TIE);
    } else {
        int32_t n = 36 + 12 * ((int32_t)SEQ_OCT(pb) - 1) + (int32_t)SEQ_KEY(pb) + s->transpose;
        n = n < 0 ? 0 : n > 127 ? 127 : n;
        /* the gate up: a new note; already up (the last step slid): the voice glides to it, no new attack */
        k = put(ev, k, max, off, 1, (uint32_t)n, (pb & SEQ_ACC) ? 1u : 0u);
        s->gate = 1;
        s->note = (uint8_t)n;
        *hold = (pb & SEQ_SLIDE) || ntm == SEQ_TIE;
    }
    s->off_pend = s->gate && !*hold;
    return k;
}

int seq_block(seq_t *s, uint32_t n, seq_ev_t *ev, int max)
{
    int k = 0, hold;
    if ((!s->running || s->kick) && s->gate) {   /* stopped, or started again: the gate down first */
        k = put(ev, k, max, 0, 0, s->note, 0);
        s->gate = 0;
        s->off_pend = 0;
    }
    s->kick = 0;
    if (!s->running)
        return k;
    if (s->src == SEQ_INT) {
        uint32_t end = n << 16, q = s->step_q16;
        for (;;) {
            if (s->off_pend && s->t_off < end && s->t_off <= s->t_next) {
                k = put(ev, k, max, s->t_off >> 16, 0, s->note, 0);
                s->gate = 0;
                s->off_pend = 0;
            } else if (s->t_next < end && k < max - 1) {
                uint32_t t = s->t_next;
                k = do_step(s, t >> 16, ev, k, max, &hold);
                s->t_off = t + q / 2u;  /* a plain note's gate: half a step */
                s->t_next = t + q;
            } else
                break;
        }
        s->t_next -= s->t_next < end ? s->t_next : end;   /* (only short of end if the events ran out) */
        if (s->off_pend)
            s->t_off -= s->t_off < end ? s->t_off : end;
    } else {
        while (s->pend && k < max - 1) {   /* the clocks that came before this block, at its first frame */
            if (s->clk == 0)
                k = do_step(s, 0, ev, k, max, &hold);
            else if (s->clk == 3 && s->off_pend) {   /* half a step: the third clock */
                k = put(ev, k, max, 0, 0, s->note, 0);
                s->gate = 0;
                s->off_pend = 0;
            }
            s->clk = (uint8_t)(s->clk == 5 ? 0 : s->clk + 1);
            s->pend--;
            s->since = 0;
        }
        s->since += n;
        if (s->since > EXT_TIMEOUT) {   /* no clock for 1 s: stopped (the gate drops at the next block) */
            seq_stop(s);
            if (s->gate) {
                k = put(ev, k, max, 0, 0, s->note, 0);
                s->gate = 0;
            }
        }
    }
    return k;
}

void seq_pack(const seq_t *s, uint8_t *rec)
{
    uint32_t p, i;
    *rec++ = s->bpm;
    *rec++ = s->src;
    *rec++ = s->next;
    for (p = 0; p < SEQ_PATS; p++)
        *rec++ = s->pat[p].len;
    for (p = 0; p < SEQ_PATS; p++)
        for (i = 0; i < SEQ_STEPS; i++)
            *rec++ = s->pat[p].pitch[i];
    for (p = 0; p < SEQ_PATS; p++)
        for (i = 0; i < SEQ_STEPS; i += 4u)
            *rec++ = (uint8_t)(s->pat[p].time[i] | s->pat[p].time[i + 1u] << 2 | s->pat[p].time[i + 2u] << 4 |
                               s->pat[p].time[i + 3u] << 6);
}

int seq_unpack(seq_t *s, const uint8_t *rec)
{
    const uint8_t *len = rec + 3, *pitch = len + SEQ_PATS, *time = pitch + SEQ_PATS * SEQ_STEPS;
    uint32_t p, i;
    if (rec[0] < SEQ_BPM_MIN || rec[0] > SEQ_BPM_MAX || rec[1] > SEQ_EXT || rec[2] >= SEQ_PATS)
        return 1;
    for (p = 0; p < SEQ_PATS; p++)
        if (len[p] < 1u || len[p] > SEQ_STEPS)
            return 1;
    for (i = 0; i < SEQ_PATS * SEQ_STEPS; i++)
        if (SEQ_KEY(pitch[i]) > 12u || SEQ_OCT(pitch[i]) > 2u)
            return 1;
    for (i = 0; i < SEQ_PATS * SEQ_STEPS; i++)
        if ((time[i >> 2] >> (2u * (i & 3u)) & 3u) > SEQ_REST)
            return 1;
    seq_set_bpm(s, rec[0]);
    s->src = rec[1];
    s->next = s->cur = rec[2];
    for (p = 0; p < SEQ_PATS; p++) {
        s->pat[p].len = len[p];
        for (i = 0; i < SEQ_STEPS; i++) {
            uint32_t j = p * SEQ_STEPS + i;
            s->pat[p].pitch[i] = pitch[j];
            s->pat[p].time[i] = (uint8_t)(time[j >> 2] >> (2u * (j & 3u)) & 3u);
        }
    }
    return 0;
}
