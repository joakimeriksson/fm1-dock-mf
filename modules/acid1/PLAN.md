# Plan: ACID1, round 3

## Approach
The voice (`dsp/`, ATEK303/Open303) and round 2's pattern engine stay as they are. The `seq.c`/`seq.h` engine (plain C, no host calls) gains a track mode: 4 songs of up to 16 entries, a PATTERN/SONG play mode, and a single shared rule for which pattern comes after the current one, so the chain moves on at the step boundary with no gap. The settings record goes to a new `ACD3` format (about 222 B). It is still read from round 2's `ACD2` and round 1's `ACD1`. Its pack/unpack moves into plain C so that a host-side test can check a "power cycle". Factory content (patterns 1-4 and a demo song 1) is written by a new `seq_factory()`. The wrapper `acid1_module.c` gets four changes: panel keys at velocity 90, an EXT header with no BPM, a song-write page, and the note-key LEDs showing the step. A committed `sim/onsets.py` measures step timing. Nothing in `dsp/` changes.

## Files
- `modules/acid1/module.cfg`: `version = 3`. Everything else is unchanged: `sources = dsp/acid_voice.c` (the top-level `*.c` are built without being named), `includes = dsp`, `cflags = -mcpu=r3 -mfprev1 -ffp-contract=off -Os`, the voice `-O2`, and `kind = module`. **Never commit `-DAC_PROBE`**.
- `modules/acid1/dsp/*`: unchanged. The headers stay GPL-3.0-or-later / MIT / MPL-2.0.
- `modules/acid1/seq.h`, `seq.c`: changed, and still `/* SPDX-License-Identifier: GPL-3.0-only */`. New in `seq_t`:
  - `uint8_t song[4][16]` holds pattern indices 0..7 in RAM. `uint8_t song_len[4]` is 0..16.
  - `uint8_t mode` (`SEQ_MPAT`/`SEQ_MSONG`) and `uint8_t song_pick` are written by the main loop, only while stopped.
  - `uint8_t song_cur, entry` belong to the audio interrupt.
  - `volatile uint16_t pos`: `cur << 8 | step` of the step sounding. It is written as one halfword in `do_step`, before `cur` switches at a wrap, and replaces the main loop's use of `shown` + `cur`, which can disagree at a pattern boundary.

  New or changed functions:
  - `static uint32_t follow(const seq_t*)`: the pattern after the current one. In PATTERN mode it is `next`. In SONG mode it is `song[song_cur][(entry+1) % song_len[song_cur]]`.
  - `do_step`: on a wrap, take `np` from `follow()`, and in SONG mode advance `entry`. This keeps the tie/slide lookahead across the boundary correct.
  - `seq_start`:
    - SONG mode from the top: `song_cur = song_pick`, `entry = 0`, `step = 0`, `cur = song[song_cur][0]`.
    - SONG mode, continue: keep `entry`, `cur` and `step`, and do not reload `cur` from `next`.
    - If `song_len == 0`, it does not start.
    - PATTERN mode is as before.
  - `void seq_factory(seq_t*)` replaces `seq_demo`. It writes 4 original patterns and song 1 = 1-1-2-2-3-3-4-1. Slots 5-8 and songs 2-4 are empty.
  - Record functions, all plain C:
    - `#define SEQ_REC3_SIZE (4+9+171+36+2)` = 222 B.
    - `int seq_rec_unpack(seq_t*, uint8_t v[9], const uint8_t *rec, uint32_t n)` accepts `ACD3` (n = 222) or `ACD2` (n = 184; the knobs and patterns, with the demo song added). It validates every field: knobs ≤ 127, BPM, src, pattern < 8, len 1-16, key ≤ 12, octave ≤ 2, time ≤ 2, song length 0-16, entry nibbles 1-8, mode ≤ 1, and song pick < 4. It changes nothing unless all of them are good.
    - `void seq_rec_pack(const seq_t*, const uint8_t v[9], uint8_t *rec)`.
    - Songs are stored as 4 × (length byte + 8 bytes of nibbles, value 1-8), then mode and song pick.
- `modules/acid1/acid1_module.c`: changed, still GPL-3.0-only. It changes in these places:
  - `key_down`;
  - the header in `draw`;
  - `enc`/`ui` for the SEQ page's mode and song;
  - the new `PG_SONGW`;
  - `draw_strip` (from `pos`);
  - the new `key_leds()`;
  - `save_record`/`load_record` (through `seq_rec_*`);
  - `init` and `release`;
  - the header comment, which must cover every new control.
- `modules/acid1/sim/onsets.py`: new, `# SPDX-License-Identifier: GPL-3.0-only`, standard library only (`wave`, `struct`, `argparse`).
  - It reads a `sim.wav`. Handle the sample width the header gives; check `hb_host_sim.c`'s `wav_header`.
  - It finds the onsets: a short-window RMS (32 frames) rising more than 10 dB over the window before it, with a hold-off of half a step.
  - For each onset it prints the frame, the spacing, the error against a grid, and a rough frequency from zero crossings over the first 2048 frames.
  - The grid is `--bpm B` (frames a step = 44117.647·15/B), anchored at `--start-ms` or at the first onset; it can be piecewise with `--bpm2 B --at-ms T`.
  - It summarises the mean spacing, the worst |error| in frames and ms, the drift (the last onset's error minus the first's), and the onset count. It exits non-zero if the worst error is over `--tol` frames (default 44).
- `modules/acid1/sim/rec_test.c`: new, GPL-3.0-only, a host-side test of `seq.c` alone. Build it with `cc -fsanitize=address,undefined -I modules/acid1 modules/acid1/sim/rec_test.c modules/acid1/seq.c -o build/rec_test`, in Docker `gcc:14` on a Mac. It checks:
  - that 8 random valid patterns and 4 songs survive pack → unpack → pack byte for byte;
  - that each corrupted field (an entry nibble of 0 or 9, a length of 17, a key of 13, a time of 3, a bad magic) is refused and changes nothing;
  - that a hand-built `ACD2` record keeps its patterns and knobs and gains the demo song;
  - that `seq_factory` gives 4 distinct non-empty patterns. It prints each pattern's counts of rests, slides + ties, octave changes and accents for the pull request.
- New scripts in `modules/acid1/sim/` (described under Steps): `keys.txt`, `song_int.txt`, `song_ext.txt`, `song_write.txt`, `leds.txt`, `piece3.txt`, `piece4.txt`, `piece5.txt`. `seq_steps.txt` gets an all-NOTE test pattern written through the panel, for `onsets.py`, if it does not have one already. All of round 1's and round 2's scripts stay and must still run.
- `spec.toml`, `PLAN.md`: the dispatcher's. Not edited.

## The spec, point by point
- **cpu_worst_pct 35** (measured at 32.9 % in round 2):
  - Song mode adds one `follow()` call per step and one compare per wrap, all in the interrupt; under 0.1 % (estimated).
  - The key LEDs are main-loop work.
  - Checked by the fm1-emu worst block in `report.json`, compared with the baseline from step 1.
- **ram_kib 20**: songs 4×17 B, the record buffer +38 B, the LED cache 16 B and a few bytes of state, about +140 B (estimated). Checked by `report.json`'s RAM.
- **flash_kib 80**: about +3-5 KiB in all (estimated). The parts:
  - the song engine and record about 1 KiB;
  - the song page and screen about 2-3 KiB;
  - the factory patterns 4×33 B;
  - LED code about 0.3 KiB.

  Checked by the `.dock` size in `report.json`, compared with step 1's figure.
- **polyphony 1**: unchanged (one `ac_voice_t`).
- **design.engine / extras**: no change to `dsp/`. Checked by round 1's and round 2's scripts and pieces, which must sound the same.
- **design.accent**:
  - In `key_down`, outside write mode, use `post(EV_ON, n, arg > 0 ? (uint32_t)arg : 90u)`. Today a key arriving as velocity 0 plays at 100, which is accented. A sensed key keeps its own velocity.
  - Write-mode audition stays at 90/127.
  - Transposing keys never reach the note stack.
  - MIDI is unchanged: `vel >= 100` is accented.
  - Steps are unchanged: the accent flag plays as 127, a plain step as 90.

  Checked by `sim/keys.txt` (the panel-key target).
- **design.sequencer**: unchanged. Checked by round 2's `seq_steps.txt` and `seq_write.txt`, unchanged in outcome.
- **design.transport, EXT header**:
  - In `draw()`, the header text is `"EXT"` plus the state when `src == SEQ_EXT`, with no BPM.
  - It is `"INT 125"` in INT.
  - In SONG mode it adds `" S<n>"`.

  Checked by a `shot` in `seq_ext.txt` and `song_ext.txt`, quoted in the pull request.
- **design.song**:
  - **SEQ page**:
    - SEL (`HB_BTN_SEL`, unused so far) toggles PATTERN/SONG. It stops the sequencer first, as GLO does.
    - In SONG mode, ALGORITHM picks the song (1-4); it takes effect at the next start. In PATTERN mode it picks the pattern, as before.
    - PLAY or FA starts from entry 1 step 1. FB continues from the entry and step where it stopped.
  - **Chaining**: `do_step` and `follow()`, so the next pattern's step 1 falls on the next step boundary, with the same grid and Q16 accumulator.
  - **Looping**: the entry wraps modulo `song_len`.
  - **Clock and transpose**: unchanged paths.
  - **Song-write page `PG_SONGW`**:
    - Entering:
      - REC on the SEQ page in SONG mode enters it. Elsewhere REC enters pattern write, as before.
      - Entering stops the sequencer.
      - REC or SEQ leaves it.
    - Editing:
      - SELECT moves the cursor over 0..len, where position len is the append slot, shown as `+`.
      - ALGORITHM picks the song.
      - Keys 7..14 (C4..G4) write patterns 1..8 at the cursor. They overwrite, or append at `+` if len < 16, and the cursor moves on.
      - ENV inserts a copy of the entry at the cursor (1 at `+`).
      - LFO deletes the entry at the cursor.
      - EDIT held + LFO clears the song.
    - Screen:
      - The strip shows the entries as digits, with the cursor in red.
      - The info line reads `SONG n  E<cur+1>/<len>  PAT p`.
      - The help line lists the keys.

  Checked by `song_write.txt` (`shot`s), `song_int.txt` and `song_ext.txt`.
- **design.factory**: `seq_factory()`, new data written for this module. The four lines:
  - (1) a 16th line, 14-16 NOTE steps, at most 1 rest;
  - (2) at least 6 slides + ties;
  - (3) at least 4 octave changes (DN/UP) and at least 5 accents;
  - (4) at least 5 rests.

  Each is in a different key area or rhythm, so no two are alike. Song 1 is 1-1-2-2-3-3-4-1. Checked by `rec_test`'s counts (listed in the pull request) and piece 3 by ear.
- **design.patterns**: `ACD3`, 222 B ≤ 240. `load_record` tries, in order:
  1. `H->load(rec, 222)` with magic `ACD3`;
  2. then `H->load(rec, 184)` with magic `ACD2`, which keeps its patterns and knobs and adds the demo song (the spec's first choice; the pull request says so);
  3. then round 1's `ACD1` knobs;
  4. else the factory content.

  The sim's `h_load` requires the exact size, hence the separate loads. Every field is validated in `seq_rec_unpack`. Checked by `rec_test`.
- **design.startup**: `running = 0` at init. Checked by the behaviour levels and accept[1].
- **design.leds**:
  - `key_leds()` is called from `draw()` only, and computes 16 states:
    - While running: read `pos` once, giving pattern `p = pos >> 8` and step `s = pos & 15`. Key `s` is 1. A step `i < len` that is NOTE or TIE is 2 (a TIE holds a note; the pull request says so). Rests and steps past the length are 0.
    - In pattern write: the same over `wpat()`, with `wcur` as 1.
    - Otherwise: all 0. This includes song write.
  - `H->led(HB_LED_KEY(i), st)` is called only where a state differs from the cache `key_led[16]`.
  - `release()` sets all 16 to 0 and resets the cache. The LED cache is reset on `full` redraw as well.
  - Under `#ifdef HB_SIM` (which hbsim defines), each change also goes to `H->log_u32("acid1 leds ", ms<<16 | lit<<8 ...)`. Equivalently, log one line per change with the lit step and the glow mask, so a script can record them. The sim's own `h_led` is a stub, and `sdk/` is not changed.

  Checked by `leds.txt`: 2 bars quoted from its log in the pull request.
- **controls** (CC 3, 5, 70-72, 74-77): unchanged.
- **accept[0] pitch** (A3 220 Hz ±5 cents): the voice is unchanged. Checked by `report.json` accept[0].
- **accept[1] level** (-6 ±4 dBFS, velocity 127, fresh init): OUT_GAIN stays at 31 900. Checked by `report.json` accept[1].
- **target, panel key velocity**: `sim/keys.txt` covers it:
  - `on 45 127` / `off`, then the same pitch from a key: `kd 4` with OCT- once, since key k plays `53+12·oct+k`.
  - It is played with DECAY (CC 72) at 0 and again at 127.
  - `on 45 90` is played at both DECAY settings as well.

  The pull request quotes the peaks from `sim.json` per phase: the key must be ≥ 3 dB under the accent. It also quotes the tail lengths (to -40 dB) from the WAV; the key's lengths must match velocity 90's.
- **target, OUT_GAIN**: in step 1, run accept[1] with 31 900 (committed) and with a temporary 22 800 (not committed; output kept in a copy of `build/check`). The pull request gives both figures (the ratio predicts -2.9 dB) and explains the -14.9 dBFS baseline. Find it in round 2's pull request and scripts (another patch, plain velocity, or a different measure) and say which; if it cannot be found, say so.
- **target, INT timing**: run `onsets.py --bpm 125` on the `seq_steps.txt` run over 64 steps. Required: worst |error| ≤ 44 frames and drift ≤ 44. The pull request quotes the command and its summary.
- **target, song chaining**: `song_int.txt` sets up and plays the test song:
  - pattern 5 is written at length 12, all NOTE, an octave up;
  - pattern 6 at length 16, all NOTE, low;
  - song 2 = 6-5-6-5, played in SONG mode at 125 INT for 2 passes.

  `onsets.py` checks it: a uniform grid, 112 onsets, and the frequency column switching low/high exactly at 16/12-step boundaries.
- **target, song under clock**: `song_ext.txt` uses EXT, song 2, `clk 100`, `rt 250`, `clk 140` mid-way, `rt 252`, `rt 251` (resumes at the right entry, seen in the frequency column and in a `shot`), then `rt 250` (back to entry 1). `onsets.py` runs with `--tol 256` (one block) against the clock grid.
- **target, power cycle**: `rec_test` checks it, since a script cannot re-init the sim. It covers byte-identical repacking, corrupt records → factory content, and an ACD2 record keeping its patterns. The pull request says this is measured by `rec_test`, not by the harness.

## Steps
1. **Baseline.** Run `check_module.py` on round 2 unchanged. Note CPU, RAM, `.dock` size and accept[0]/[1]. Then do the OUT_GAIN 22 800 measurement and revert it. (then: `check_module.py`)
2. **Panel velocity 90 and the EXT header.** Write `sim/keys.txt`. (then: `hbsim.py modules/acid1 modules/acid1/sim/keys.txt`, `hbsim.py … sim/seq_ext.txt` with a `shot`, `check_module.py`)
3. **`pos` in `seq.c` and `draw_strip` reading it.** Replace `seq_demo` with `seq_factory`. (then: `hbsim.py` with `seq_int.txt` and `seq_steps.txt`, `check_module.py`)
4. **Song engine and record.**
   - Add the song fields, `follow()`, the `seq_start`/`do_step` changes, `seq_rec_pack`/`unpack` with ACD3 and ACD2, and `load_record`/`save_record` through them.
   - Write and run `sim/rec_test.c`.
   - The SEQ page's SEL/ALGORITHM, so a song can be played.

   (then: `rec_test`, `check_module.py`)
5. **`PG_SONGW`, the song page and its screen.** Write `song_write.txt` (with `shot`s), `song_int.txt` and `song_ext.txt`. (then: `hbsim.py` with each, `check_module.py`)
6. **`sim/onsets.py`.** Run it on `seq_steps`, `song_int` and `song_ext`, and keep the outputs under `build/`. (then: the three `onsets.py` runs)
7. **`key_leds()` and its `HB_SIM` log; `release()` turns them off.** Write `sim/leds.txt`, which plays 2 bars of a pattern, 2 bars of a song, a stop, and pattern write with cursor moves. (then: `hbsim.py … sim/leds.txt`, `check_module.py`)
8. **Pieces.**
   - `piece3.txt`: the demo song from a fresh init, a CC 74 sweep from 20 to 110, a stop, and a 5 s tail.
   - `piece4.txt`: the test song under clock at 100 then 140 BPM, then Stop, Continue and Start.
   - `piece5.txt`: keys with DECAY swept, then the same keys transposing.

   Run every round 1 and round 2 script too, then the final `check_module.py`. The pull request lists measured, estimated and hardware-unverified claims.

## Risks
- **DECAY and an unaccented note's length.**
  - In Open303, DECAY sets the filter envelope of plain notes; the amp envelope may not follow it. The "length" may therefore show as brightness decay, not as level decay.
  - Measure in step 2 for both the key and MIDI velocity 90; the target only asks that they match.
- **`H->load` with a size different from what was saved.**
  - The sim refuses. Read fm1-dock's own `load` (in `$FM1_DOCK/firmware/dock/`) to see what the real host does with 184 vs 222.
  - If it returns the first n bytes of a longer record, try `ACD3` first (as planned). If it refuses a larger n, the ACD2 path still works.
- **`pos` and `cur` across the pattern wrap.** The LEDs and the strip must use `pos` only, or step 16 of the old pattern would show against the new one for one pass.
- **Onset detection in `onsets.py`.** A slide or tie gives no attack, so the timing runs use all-NOTE patterns only. With resonance high, the RMS rise may be smeared; use the scripts' panel defaults with cutoff up.
- **Flash.** Round 2's size has not been read yet. If step 1 shows over 74 KiB, the song page must be lean: digits drawn with `H->text`, no new bitmaps.
- **`sim/rec_test.c`.** Confirm that `hbmod.py` and `hbsim.py` take only the top-level `*.c` and not `sim/*.c`. If they glob deeper, move the test out of the module's tree under `build/`, or ask.

## Stop if
- accept[0], accept[1], the CPU (35 %), RAM (20 KiB) or flash (80 KiB) fail and can only be met by changing a budget, a tolerance or `dsp/`.
- The record cannot be kept within 240 B with every field the spec lists.
- DECAY does not change a velocity-90 note's length at all in the unchanged voice, so the panel-key target would need an engine change. Report the measurement.
- Recording the LED calls would need a change to `sdk/` or `tools/`: the `HB_SIM` log must do, or stop and say so.
- An ACD2 record cannot be read on the real host without a change to fm1-dock.
- The factory lines turn out to resemble a published pattern: rewrite them, and never transcribe one.
