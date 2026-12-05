/* SPDX-License-Identifier: GPL-3.0-only */
/* ACID1's sequencer: 8 patterns of 16 steps as the TB-303's (the TB-303 Owner's Manual, Roland 1981, for the
 * behaviour only; no code of anyone's), its own tempo (INT) or MIDI clock (EXT, 24 ppqn: 6 clocks a step). New code
 * for this module. Plain C: no host calls, no allocation, no double.
 *
 * A step's pitch byte: bits 0-3 the key (0..12, C..C), bits 4-5 the octave (0 DOWN, 1 normal, 2 UP), bit 6 accent,
 * bit 7 slide. Its time: 0 note, 1 tie, 2 rest. The note played is 36 + 12 * (octave - 1) + key + transpose (C2 the
 * pattern's C), within 0..127.
 *
 * Threads: seq_block(), seq_start(), seq_stop() and seq_clock() run in the audio interrupt only (render() and the
 * realtime MIDI the host hands the module just before it). The main loop writes the patterns, `next`, `src` and
 * `step_q16` (a byte or a word at a time) and reads the rest. */
#pragma once
#include <stdint.h>

#define SEQ_STEPS 16u
#define SEQ_PATS 8u
#define SEQ_BPM_MIN 60u
#define SEQ_BPM_MAX 200u
#define SEQ_BPM_DEF 125u
#define SEQ_REC_SIZE (3u + SEQ_PATS + SEQ_PATS * SEQ_STEPS + SEQ_PATS * SEQ_STEPS / 4u)   /* 171 bytes */

#define SEQ_KEY(p) ((p) & 15u)
#define SEQ_OCT(p) (((p) >> 4) & 3u)
#define SEQ_ACC 0x40u
#define SEQ_SLIDE 0x80u
#define SEQ_PITCH(key, oct, acc, slide) ((uint8_t)((key) | (oct) << 4 | ((acc) ? SEQ_ACC : 0u) | ((slide) ? SEQ_SLIDE : 0u)))
enum { SEQ_NOTE = 0, SEQ_TIE = 1, SEQ_REST = 2 };
enum { SEQ_INT = 0, SEQ_EXT = 1 };

typedef struct {
    uint8_t len;                        /* 1..16 */
    uint8_t pitch[SEQ_STEPS];
    uint8_t time[SEQ_STEPS];
} seq_pat_t;

typedef struct {                        /* what render() does at frame `off` of the block */
    uint16_t off;
    uint8_t on;                         /* 1: the gate up (or a slide to `note` if it is up already); 0: down */
    uint8_t note, acc;
} seq_ev_t;

typedef struct {
    seq_pat_t pat[SEQ_PATS];
    uint8_t next;                       /* the pattern picked: played from the start or the next pattern's end */
    uint8_t cur;                        /* the pattern playing */
    uint8_t src;                        /* SEQ_INT / SEQ_EXT */
    uint8_t bpm;                        /* INT's tempo (the main loop's: step_q16 follows it) */
    uint32_t step_q16;                  /* INT: frames a step, Q16 */
    /* the audio interrupt's */
    uint8_t running, kick, step, shown; /* shown: the step sounding (for the screen) */
    uint8_t gate, note, off_pend, clk, pend;
    int8_t transpose;
    uint32_t t_next, t_off;             /* INT: the next step's start and the gate's end, Q16 frames from the block */
    uint32_t since;                     /* EXT: frames since the last clock */
} seq_t;

void seq_clear(seq_t *s);               /* 8 empty patterns, INT at 125 BPM, stopped */
void seq_demo(seq_pat_t *p);            /* the demo line (written for this module) */
void seq_set_bpm(seq_t *s, uint32_t bpm);
void seq_start(seq_t *s, int from_top);
void seq_stop(seq_t *s);
void seq_clock(seq_t *s);               /* one F8 */
/* the gate events of the next n frames, in order of offset; returns their number (at most max) */
int seq_block(seq_t *s, uint32_t n, seq_ev_t *ev, int max);
/* the patterns, the tempo, the clock source and the pattern picked, SEQ_REC_SIZE bytes; unpack checks every field
 * and changes nothing unless all are good (0: unpacked) */
void seq_pack(const seq_t *s, uint8_t *rec);
int seq_unpack(seq_t *s, const uint8_t *rec);
