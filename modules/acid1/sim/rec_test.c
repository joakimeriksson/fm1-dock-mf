/* SPDX-License-Identifier: GPL-3.0-only */
/* ACID1, round 3: a test of seq.c's record on this computer (not part of the module: hbmod.py and hbsim.py build only
 * the module directory's own *.c, not sim/). What a power cycle keeps, without the harness:
 *   - 200 random valid states: pack -> unpack -> pack is byte for byte the same
 *   - each bad field (magic, a knob, the tempo, a length of 17, a key of 13, a time of 3, a song entry of 0 or 9, a
 *     song length of 17, an entry past the length, the mode, the song picked, the length asked for) is refused and
 *     changes nothing
 *   - round 2's "ACD2" record keeps its knobs and patterns and gets the demo song
 *   - seq_factory(): 4 distinct patterns with notes; their counts (rests, slides + ties, DOWN/UP notes, accents)
 * Build and run (on a Mac in Docker gcc:14):
 *   cc -std=c11 -Wall -fsanitize=address,undefined -I modules/acid1 modules/acid1/sim/rec_test.c modules/acid1/seq.c \
 *      -o build/rec_test && build/rec_test */
#include <stdio.h>
#include <string.h>
#include "seq.h"

static uint32_t rs = 12345u;
static uint32_t rnd(uint32_t n) { rs = rs * 1664525u + 1013904223u; return (rs >> 8) % n; }
static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

static void random_state(seq_t *s, uint8_t *v)
{
    uint32_t p, i;
    seq_clear(s);
    for (i = 0; i < SEQ_KNOBS; i++)
        v[i] = (uint8_t)rnd(128);
    seq_set_bpm(s, SEQ_BPM_MIN + rnd(SEQ_BPM_MAX - SEQ_BPM_MIN + 1u));
    s->src = (uint8_t)rnd(2);
    s->next = (uint8_t)rnd(SEQ_PATS);
    for (p = 0; p < SEQ_PATS; p++) {
        s->pat[p].len = (uint8_t)(1u + rnd(SEQ_STEPS));
        for (i = 0; i < SEQ_STEPS; i++) {
            s->pat[p].pitch[i] = SEQ_PITCH(rnd(13), rnd(3), rnd(2), rnd(2));
            s->pat[p].time[i] = (uint8_t)rnd(3);
        }
    }
    for (p = 0; p < SEQ_SONGS; p++) {
        s->song_len[p] = (uint8_t)rnd(SEQ_SONG_MAX + 1u);
        for (i = 0; i < s->song_len[p]; i++)
            s->song[p][i] = (uint8_t)rnd(SEQ_PATS);
    }
    s->song_len[0] = 4;                 /* the corruption tests below need song 1 to have 4 entries */
    s->mode = (uint8_t)rnd(2);
    s->song_pick = (uint8_t)rnd(SEQ_SONGS);
}

int main(void)
{
    static seq_t s, t;
    uint8_t v[SEQ_KNOBS], w[SEQ_KNOBS], a[SEQ_REC3_SIZE], b[SEQ_REC3_SIZE], c[SEQ_REC3_SIZE];
    uint32_t k, p, i, q;

    /* 1. round trips */
    for (k = 0; k < 200u; k++) {
        random_state(&s, v);
        seq_rec_pack(&s, v, a);
        seq_clear(&t);
        memset(w, 0, sizeof w);
        CHECK(!seq_rec_unpack(&t, w, a, SEQ_REC3_SIZE), "state %u: refused", k);
        seq_rec_pack(&t, w, b);
        CHECK(!memcmp(a, b, SEQ_REC3_SIZE), "state %u: not the same after unpack and pack", k);
    }
    printf("round trips: 200 states, %s\n", fails ? "FAILED" : "byte for byte");

    /* 2. a bad field is refused and changes nothing (offsets: seq.c's record layout) */
    {
        static const struct { const char *what; uint32_t at; uint8_t and_, or_; } BAD[] = {
            {"magic", 0, 0xFF, 0x01}, {"knob 128", 4, 0x00, 128}, {"tempo 59", 13, 0x00, 59},
            {"tempo 201", 13, 0x00, 201}, {"clock 2", 14, 0x00, 2}, {"pattern picked 8", 15, 0x00, 8},
            {"length 0", 16, 0x00, 0}, {"length 17", 16, 0x00, 17}, {"key 13", 24, 0xF0, 13},
            {"octave 3", 24, 0xCF, 0x30}, {"time 3", 152, 0xFC, 3}, {"song length 17", 184, 0x00, 17},
            {"song entry 0", 185, 0xF0, 0}, {"song entry 9", 185, 0xF0, 9}, {"song entry 15", 186, 0x0F, 0xF0},
            {"entry past the length", 187, 0x00, 0x11}, {"mode 2", 220, 0x00, 2}, {"song picked 4", 221, 0x00, 4}};
        random_state(&s, v);
        seq_rec_pack(&s, v, a);
        for (k = 0; k < sizeof BAD / sizeof BAD[0]; k++) {
            memcpy(b, a, SEQ_REC3_SIZE);
            b[BAD[k].at] = (uint8_t)((b[BAD[k].at] & BAD[k].and_) | BAD[k].or_);
            if (BAD[k].at == 0)
                b[0] ^= 0x01;           /* (the magic: any other byte) */
            t = s;
            memcpy(w, v, sizeof w);
            CHECK(seq_rec_unpack(&t, w, b, SEQ_REC3_SIZE), "%s: taken", BAD[k].what);
            seq_rec_pack(&t, w, c);
            CHECK(!memcmp(a, c, SEQ_REC3_SIZE), "%s: changed the state", BAD[k].what);
        }
        CHECK(seq_rec_unpack(&t, w, a, SEQ_REC3_SIZE - 1u), "a length of 221: taken");
        CHECK(seq_rec_unpack(&t, w, a, SEQ_REC2_SIZE), "ACD3 at ACD2's length: taken");
        printf("bad records: %u fields and 2 lengths, %s\n", (unsigned)(sizeof BAD / sizeof BAD[0]),
               fails ? "FAILED" : "each refused, nothing changed");
    }

    /* 3. round 2's record */
    random_state(&s, v);
    seq_rec_pack(&s, v, a);
    a[3] = (uint8_t)(SEQ_MAGIC2 >> 24);
    seq_clear(&t);
    memset(w, 0, sizeof w);
    CHECK(!seq_rec_unpack(&t, w, a, SEQ_REC2_SIZE), "ACD2: refused");
    seq_rec_pack(&t, w, b);
    CHECK(!memcmp(a + 4, b + 4, SEQ_REC2_SIZE - 4u), "ACD2: knobs or patterns not kept");
    {
        static const uint8_t DEMO[8] = {0, 0, 1, 1, 2, 2, 3, 0};
        CHECK(t.song_len[0] == 8 && !memcmp(t.song[0], DEMO, 8), "ACD2: song 1 is not the demo song");
        for (p = 1; p < SEQ_SONGS; p++)
            CHECK(t.song_len[p] == 0, "ACD2: song %u not empty", p + 1u);
        CHECK(t.mode == SEQ_MPAT && t.song_pick == 0, "ACD2: not PATTERN mode, song 1");
    }
    printf("ACD2: %s\n", fails ? "FAILED" : "knobs and patterns kept, the demo song added");

    /* 4. the factory content */
    seq_clear(&s);
    seq_factory(&s);
    for (p = 0; p < 4u; p++) {
        uint32_t re = 0, st = 0, oc = 0, ac = 0, notes = 0;
        for (i = 0; i < s.pat[p].len; i++) {
            uint8_t pb = s.pat[p].pitch[i], tm = s.pat[p].time[i];
            re += tm == SEQ_REST;
            notes += tm == SEQ_NOTE;
            st += tm == SEQ_TIE || (tm == SEQ_NOTE && (pb & SEQ_SLIDE));
            oc += tm == SEQ_NOTE && SEQ_OCT(pb) != 1u;
            ac += tm == SEQ_NOTE && (pb & SEQ_ACC);
        }
        printf("factory pattern %u: %u steps, %u notes, %u rests, %u slides + ties, %u DOWN/UP notes, %u accents\n",
               p + 1u, s.pat[p].len, notes, re, st, oc, ac);
        CHECK(notes > 0, "factory pattern %u: no notes", p + 1u);
        for (q = 0; q < p; q++)
            CHECK(memcmp(s.pat[p].pitch, s.pat[q].pitch, SEQ_STEPS) || memcmp(s.pat[p].time, s.pat[q].time, SEQ_STEPS),
                  "factory patterns %u and %u the same", q + 1u, p + 1u);
    }
    for (p = 4; p < SEQ_PATS; p++)
        for (i = 0; i < SEQ_STEPS; i++)
            CHECK(s.pat[p].time[i] == SEQ_REST, "factory pattern %u not empty", p + 1u);
    CHECK(s.song_len[0] == 8 && s.song_len[1] == 0 && s.song_len[2] == 0 && s.song_len[3] == 0, "factory songs");

    printf("%s\n", fails ? "FAILED" : "all passed");
    return fails ? 1 : 0;
}
