# Plan: KITBOX

## Approach
Milestone 3 adds a 16-step sequencer to the engine and the rest of the panel to the wrapper. The voices, accent and kits of milestones 1-2 stay, and no new source file is needed.
- **Engine:** the run/stop request is adapted from `$FM1_DOCK/modules/robodrums/rd_engine.c` (GPL-3.0-only, already credited in KITBOX's headers). The step clock is new. `kb_render()` cuts the block at each step, so a step's strike lands on its exact frame with no per-frame cost.
- **Wrapper:** 16 steps on the white keys, PLAY, ENV (accent entry), FX (808/909), K1-K4, tempo, their LEDs, and a step row on the screen.
- **Three dead controls get a use:** `strike()` ignores TUNE on the clap and the cowbell, and TONE on the 808 toms. K1 and K3 would do nothing there. Each gets an effect that is neutral at 50, so the default sound stays.

## Files
- `modules/kitbox/module.cfg`: `version = 3`; the rest unchanged (`-O2 -std=c11`, `kind = module`, no FPU flags).
- `modules/kitbox/kb_engine.h` (GPL-3.0-only, header kept). New:
  - `#define KB_STEPS 16u`, `KB_STEP_VEL 99u`, `KB_STEP_ACC 112u`, `KB_BPM_MIN 40u`, `KB_BPM_MAX 250u`, `KB_NO_POS 0xFFu`
  - `typedef struct { uint16_t on[KB_INSTR], acc[KB_INSTR]; } kb_pat_t;` (44 B, one bit a step)
  - in `kb_t`:
    - main loop writes: `kb_pat_t pat`, `volatile uint32_t sps_q8`, `volatile uint32_t run_req`, `volatile uint8_t run_on`, `uint8_t bpm`
    - audio writes: `uint32_t run_done`, `int32_t counter_q8`, `uint8_t next`, `volatile uint8_t running`, `volatile uint8_t play_pos`
  - `void kb_run(kb_t *, uint32_t on)`, `void kb_tempo(kb_t *, uint32_t bpm)`, `void kb_step_toggle(kb_t *, uint32_t ins, uint32_t step)`, `void kb_step_accent(kb_t *, uint32_t ins, uint32_t step)`
- `modules/kitbox/kb_engine.c` (GPL-3.0-only, header kept; name the run request and step loop among what is adapted from `rd_engine.c`). Changes:
  - The gain loop and the frame loop of `kb_render()` move unchanged into `static void run_voices(kb_t *d, int32_t *out, uint32_t n)`. `kb_render()` keeps the requests at its top and calls it in slices.
  - `play_step()`, `kb_run()`, `kb_tempo()`, `kb_step_toggle()` and `kb_step_accent()` are new.
  - `kb_load_kit()` builds the kit in a local `kb_kit_t`, then copies it.
  - `kb_init()` sets 120 BPM, an empty pattern and `play_pos = KB_NO_POS`.
  - `strike()`: clap and cowbell TUNE, 808 tom TONE.
- `modules/kitbox/kb_module.c` (GPL-3.0-only, header kept; comment block rewritten for milestone 3). New or changed: `STEP_KEY[16]`, `accent_on`, `white_key()`, the button and encoder cases in `ui()`, `leds()`, `draw_steps()`, the hints.
- `modules/kitbox/sim/beat.txt`: new, the spec's piece.
- `modules/kitbox/sim/leds.txt`: extended. `modules/kitbox/sim/steps.txt` (accent, tempo) and `sim/knobs.txt` (K1-K4, FX): new.
- `modules/kitbox/catalog.json`: updated (see *The card*).
- Unchanged: the other `sim/` files. `sim/measure.py` is left alone and not used; figures come from the factory's `measure.py`.
- `spec.toml`, `PLAN.md`: the dispatcher's, not edited.

## The spec, point by point

### Budgets
- **`cpu_worst_pct = 25`**: the added work is a few comparisons a block, plus the strikes on a step (at most one step a block, since a 16th at 250 BPM is 60 ms). Estimated under 0.5 % more. (Checked by: the emu worst block in `report.json`, against step 1's figure.)
- **`ram_kib = 24`**: `kb_t` is about 1.3 KiB now and grows by about 70 B, the wrapper by about 60 B. Estimated under 2 KiB in total. (Checked by: RAM in `report.json`.)
- **`flash_kib = 64`**: estimated 2-3 KiB more code. (Checked by: the `.dock` size in `report.json`.)
- **`polyphony = 11`**: unchanged. A step restarts its voice through the same `strike()`.

### This milestone's accept checks
- **16ths every 125 ms ±1**:
  - The check counts frames at 24 MHz / 544, so use that rate, not `kk_seq.h`'s 44100: `sps_q8 = 169411765u / bpm`. That is 1 411 764 at 120 BPM, or 5514.7 frames = 125.00 ms.
  - The Q8 remainder carries over from step to step, so nothing drifts.
  - The default rim is 808: no noise, phase reset at each strike, about 30 ms long. Every hit is alike and falls below the detector's re-arm level.
  - (Checked by: the accept; `measure.py build/hbsim onsets --phase steps` shows each gap.)
- **PLAY lit while running**: `leds()` reads `kb.running`, which the audio side sets at the next block. (Checked by: the accept.)
- **K0 glows (2) when step 1 is set and stopped**: the kick is selected at init, and `white_key()` toggles on key down. (Checked by: the accept.)

### Earlier accept checks this change touches
- **All levels, choke, open hat, TIGHT**: moving the frame loop must not change a sample. (Checked by: every accept, and `sim.wav`'s SHA-256 in `report.json` equal to step 1's after step 2.)
- **Cowbell level (-18 to -3)**: the cowbell gets its own oscillators, so re-measure it. Recalibrate only `VG[KB_S_COW]` if it moved more than 1 dB. (Checked by: the accept.)
- **Clap and low tom levels**: the new factors are neutral at 50. (Checked by: the accepts.)
- **Session (36; 36 38 39 42; key 1)**: same paths as before.

### Design
- **Sequencer, 16 steps, internal tempo 40-250, default 120**: the core is this slicing loop:

  ```c
  while (n) {
      uint32_t m = n;
      if (d->running) {
          if (d->counter_q8 <= 0) { play_step(d); d->counter_q8 += (int32_t)d->sps_q8; }
          uint32_t due = ((uint32_t)d->counter_q8 + 255u) >> 8;
          if (due < m) m = due;
      }
      run_voices(d, out, m);
      if (d->running) d->counter_q8 -= (int32_t)(m << 8);
      out += 2 * m; n -= m;
  }
  ```

  - **Gains must be computed inside `run_voices()`, for each slice.** Today they are computed once a block and are 0 for an idle voice. A mid-block strike would otherwise lose its attack.
  - `play_step()` strikes every instrument whose `on` bit is set, in index order, at `KB_STEP_ACC` or `KB_STEP_VEL`. It writes `play_pos`, then advances `next` modulo 16.
  - A step holding both hats plays the open one, which is struck last. This is what two MIDI notes in one block do today.
  - PLAY always starts from step 1. Stop sets `play_pos = KB_NO_POS`, and the voices ring out.
  - CC 120/123 stop the voices, not the sequencer.
- **Tempo control**: the spec gives a range but names no control. Use the SELECT encoder (`HB_ENC_SELECT`), 1 BPM a detent, clamped, shown on the screen. It is free in every milestone's design (the ratchet uses the SEL *button*). Say so in the pull request.
- **Accent per step, about +5 dB**: 112 against 99 is +1.1 dB of velocity plus `ACC`'s +4.0, estimated +5.1 dB. Its brightening is what `strike()` already does at 100 or more. (Checked by: `sim/steps.txt`, `measure.py build/hbsim level` on a phase of plain steps and one of accented steps.)
- **Accent entry (ENV)**:

  | | Step unset | Step set | Step accented |
  | --- | --- | --- | --- |
  | ENV off | sets it | clears it | clears step and accent |
  | ENV on | sets it, accented | adds the accent | removes the accent, keeps the step |

  When setting, write `acc` before `on`: the interrupt may come between them.
- **White keys**: silent, they only edit. `white_key(step)` is one function.
- **Black keys**: unchanged. They strike at 99 and select, also while running and during accent entry.
- **K1-K4**: `HB_ENC_KNOB1` to `HB_ENC_KNOB4` call `kk_turn(&VOICE[i], (uint8_t *)&kb.kit.v[sel], arg)`, the same bytes CC 20-23 set. (Checked by: `sim/knobs.txt`.)
- **FX**: toggles `kb.kit.v[sel].mode`, as CC 24 does. The cowbell is not in the spec's 808/909 list and has no difference: there FX does nothing and its LED is off.
- **Controls that did nothing**, now neutral at 50:
  - Clap TUNE: the band times `kk_exp2(((int32_t)p->tune - 50) * (Q16 / 100))`, half an octave either way.
  - Cowbell TUNE: the same factor on 540 and 800 Hz. Use the voice's own `ph/inc0` and `ph2/inc2`, reset at the strike, and build `cow` from their top bits. The shared bank then runs only for hats and cymbal.
  - 808 tom TONE: the drop is `tone * (Q16 / 25)` semitones, 0 to 4, with 2 at 50. The accent's extra semitone stays.
- **Kits**: a step can now interrupt `kb_load_kit()`, which was not possible when only the main loop struck voices. It briefly writes mode 0 and level 80, so a HYBRID snare could play once as an 808. Building the kit locally and then copying it prevents that. A kit change keeps the pattern and the tempo.
- **CC 25-30, SEQ, SEL, ARP, SAVE, MIDI clock**: later milestones. No `HB_F_MIDI_RT` yet.

### Targets
- **CPU, all 11 struck**: fm1-emu's check plays only the session, so this stays *estimated*. Give the ratio of `worst_host_ms` for `sim/all11.txt` before and after, applied to milestone 2's figure.
- **Cowbell 540 and 800 Hz ±5 %**: re-measured, as its oscillators change. (Checked by: `measure.py build/hbsim peaks --phase NAME --lo 400 --hi 1000 --n 2` on a phase with one note 56.)
- **Others due by now** (kick 50-60 Hz, snare, clap strikes, accent, kits): their code does not change at the default settings. Repeat only the clap's strikes: `measure.py build/hbsim onsets` on a clap phase, or `level` over 10 ms windows with `--at` if the detector merges them.

### The LEDs (`docs/panel.md`)
All from `leds()` in `draw()`, through `set_led()` (only on change), all off at `release()` (already so).

| LED | Off | Glow (2) | Lit (1) |
| --- | --- | --- | --- |
| PLAY (12) | - | stopped | running |
| ENV (4) | - | accent entry off | accent entry on |
| FX (2) | cowbell selected | voice on 808 | voice on 909 |
| 11 black keys | - | every voice | the selected one |
| 16 white keys | unset step | set step of the selected voice | the playhead; in accent entry, also accented steps |
| All other buttons | always, this milestone | - | - |

- The playhead wins over every other state of its key. It shows on unset steps too.
- `render()` only writes `play_pos` and `running`.
- `sim/leds.txt`, extended, must show in `build/hbsim/sim-leds.txt`:
  - at init: `PLAY 2`, `ENV 2`, `FX 2`, `K1 1`, the other black keys 2
  - `kd 0`, `kd 7`: `K0 2`, `K7 2`
  - `bd 4`, then `kd 7`: `ENV 1`, `K7 1`; `bd 4` again: `ENV 2`, `K7 2`
  - `kd 3` (snare): `K3 1`, `K1 2`, `FX 1`, and K0 and K7 to 0; `bd 2`: `FX 2`
  - `kd 25` (cowbell): `FX 0`
  - `kd 1`, `bd 12`: `PLAY 1`, then K0, K2, K4, K6, K7 ... lit in turn, about 125 ms apart, each back to 2 or 0
  - `bd 12`: `PLAY 2`, no white key left lit
  - no line ending in ` audio` or ` bad`

### The screen
- Header and four values stay (y 0-128).
- The two hint lines at y 150 and 176 are replaced by:
  - y 140: the selected voice's 16 steps as boxes, spaced as in `rd_module.c`'s `draw_grid()`: set red, accented white, unset dim (steps 1, 5, 9, 13 a little brighter), the playhead outlined or grey. Keep each box's last state and redraw only what changed.
  - y 162: `120 BPM`, `RUNNING` or `STOPPED`, and `ACCENT` while entering accents.
  - y 184-240: `kk_keys()` with PLAY RUN, ENV ACCENT, FX 808/909, SELECT TEMPO, PRESETS KIT. It uses the SMK-37's names there.
- (Checked by: `shot` lines in `sim/beat.txt`, stopped and running.)

### The card (`catalog.json`)
- **Its point now**: the drum machine has its step sequencer.
- **`description`** (about 164 characters; the check counts): "An 808 and 909 style drum machine, every voice synthesized: eleven voices, each switchable between the two machines, four kits, and a 16-step sequencer on the keys."
- **`more`** (at most 600): black keys strike and select; white keys are the 16 steps; PLAY, ENV, FX, KNOB1-4, SELECT the tempo, PRESETS the kit; GM notes, velocity 100 as accent, program change 0-3, CC 16 and 20-24; more patterns, shuffle and MIDI clock in a later version. Shorten the list of GM notes to fit.
- **`voices`**: "11 drum voices, with a 16-step sequencer". **`tags`**: add `sequencer`.
- **`save`** (60-200): nothing is saved yet; the pattern lasts until another module is picked, a kit's edits until the next kit.
- **`alt`** (at most 180): add the step row and the tempo.

## Steps
1. **Baseline.** Run `check_module.py` on the untouched module, and `hbsim.py` with `sim/kit.txt` and `sim/all11.txt`. Note the accept values, the emu worst block, `sim.wav`'s SHA-256 and `worst_host_ms`.
2. **Split `kb_render()`** into requests plus `run_voices()`, with no sequencer yet. (Then: `check_module.py`; `sim.wav`'s SHA-256 and all accept values as in step 1.)
3. **The sequencer in the engine**, with `white_key()` and PLAY in `ui()`. (Then: `check_module.py`: the 125 ms accept passes; the two LED accepts still fail.)
4. **LEDs**: PLAY, ENV, FX, white keys, playhead. (Then: `check_module.py`, all accepts pass; `hbsim.py` with `sim/leds.txt`, read `sim-leds.txt`.)
5. **Accent entry and tempo.** `sim/steps.txt`: plain rim steps, then accented; then tempo at both clamps (`enc 0 200`, `enc 0 -300`). (Then: `measure.py ... level` for the accent; `measure.py ... onsets`: 60 ms gaps at 250 BPM, 375 ms at 40.)
6. **K1-K4, FX, `kb_load_kit()` built locally, and the clap, cowbell and tom controls.** `sim/knobs.txt`: every voice struck with each knob at 0, 50 and 100 and in both modes. (Then: no clipping, no wild sample and no UBSan line; `sim/cc.txt` again; `check_module.py`.)
7. **The screen.** (Then: `hbsim.py` with `shot` lines; look at the pictures.)
8. **`sim/beat.txt`**, entered on the panel, 120 BPM, four bars. (Then: `hbsim.py` with it.)
   - Kick on 1, 5, 9, 13 (keys 0 7 14 21); snare on 5 and 13 (7 21); clap on 13 (21).
   - Closed hat on all 16; open hat on 3, 7, 11, 15 (4 11 18 24), so the next closed hat chokes it.
   - Accents on kick 1 and snare 13. Change the kit once while it runs.
9. **Card, comments, `version = 3`, full `check_module.py`.** The pull request quotes:
   - *measured*, with commands: every accept, the accent in dB, step gaps at 40, 120 and 250 BPM, the cowbell's pitches, the LED lines above
   - *estimated*: the all-11 CPU figure
   - *hardware-unverified*: the feel of the panel, the glow's brightness, CPU on an FM-1
   - for the maintainer: tempo is on SELECT; both hats on one step play the open one; clap TUNE, cowbell TUNE and 808 tom TONE are new

## Risks
- **Mid-block strikes.** Stale gains would make steps start late or silent by up to 5.8 ms, and the mean interval would still pass. In step 3, also read the individual gaps from `measure.py ... onsets`: each should be within about 1 ms of 125.
- **CPU under a full pattern.** With every voice on every step, the load stays near the all-11 figure all the time, and the check does not play that. If step 1's session figure is above about 11 %, the all-11 estimate nears 25 %; report it. First lever: skip the metal bank unless a hat or cymbal sounds (step 6 does this for the cowbell).
- **Playhead in accent entry.** Accented steps and the playhead are both lit, so the light seems to pause on an accented step. The spec asks for both. Mention it to the maintainer and do not invent a third state.
- **LED timing.** The harness draws every 23 ms, so logged playhead times jitter by that much. Judge timing from the sound, not from `sim-leds.txt`.
- **Drawing while running.** The step row changes about 8 times a second. Redraw two boxes a step, not the row.
- **What this commits later milestones to:**
  - All edits go through `kb_step_toggle()` and `kb_step_accent()`, so milestone 4 can turn `pat` into an array behind them.
  - The slicing loop takes further events (flam, shuffle, ratchets) as more reasons to end a slice. MIDI clock replaces `counter_q8` as the source of steps.
  - `kb_pat_t` is 44 B, leaving room for flam, ratchet and probability in the spec's 120 B a pattern.
  - `white_key()` is where milestone 4's pattern page and milestone 5's held SEL branch off.
  - The SELECT encoder is the tempo's; ALGORITHM stays free.

## Stop if
- The 125 ms accept fails although `measure.py` shows even gaps, or an earlier milestone's accept can pass only by changing a tolerance, the session or a script.
- The emu worst block goes over 25 % and the lever above does not bring it back.
- An LED state the spec asks for contradicts `docs/panel.md` in a way not covered here.
- Any part would need `float`, a 64-bit division, a host call from `render()`, a sample or ROM data, or a change to `tools/`, `sdk/`, `config/`, `tests/`, `spec.toml` or fm1-dock.
