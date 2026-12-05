# Plan: ACID1, round 2

## Approach
Round 1's voice (`dsp/acid_voice.c`, the ATEK303 voice built on Open303) does not change. This round adds three things. First, a new engine file `seq.c`/`seq.h` in plain C with no host calls: 8 patterns of 16 steps, the step logic (note, tie, rest, slide, accent, octave), and an INT/EXT transport that reports gate events with their sample offsets inside each block. Second, the wrapper `acid1_module.c` gets a `midi()` entry with `HB_F_MIDI_RT` (as in `$FM1_DOCK/modules/atek303/atek303_module.c`) and `HB_F_PANEL`, so the module owns PLAY, REC and the keys. It also gets a pattern-write mode, a sequencer area on the screen, and a settings record that holds the knobs and all 8 patterns. Third, `render()` splits each block at step boundaries so a step starts on its exact sample. `OUT_GAIN` is also set once, so the accented level from a fresh init comes out at -6 dBFS.

## Files
- `modules/acid1/module.cfg`: `version = 2`. Set `sources = dsp/acid_voice.c seq.c`. `includes = dsp` and the cflags stay as they are (`-mcpu=r3 -mfprev1 -ffp-contract=off -Os`, voice `-O2`). `kind = module`.
- `modules/acid1/dsp/acid_voice.{c,h}`, `dsp/fastmath.h`, `dsp/LICENSE-open303.txt`: unchanged. Their headers stay as they are (GPL-3.0-or-later / MIT / MPL-2.0).
- `modules/acid1/seq.h`, `modules/acid1/seq.c`: new, `/* SPDX-License-Identifier: GPL-3.0-only */`. They hold the sequencer engine and use no host calls and no `double`. Contents:
  - `seq_pat_t { uint8_t len; uint8_t pitch[16]; uint8_t time[16]; }`. In `pitch`, bits 0-3 are the key (0..12, C..C), bits 4-5 the octave (0 DOWN, 1 normal, 2 UP), bit 6 accent and bit 7 slide. `time` is 0 note, 1 tie or 2 rest.
  - `seq_t`: `pat[8]`, the current pattern, `step`, `running`, `src` (INT/EXT) and `bpm`. For INT it also holds a Q16 frame accumulator, `step_q16 = (uint32_t)(SR*15/bpm*65536)` (5294.1 frames at 125 BPM), recomputed only when the tempo changes. For EXT it holds the clock count within the step (0..5), the pending F8 count and the frames since the last F8. It also holds `transpose`, the gate state and the note sounding.
  - `void seq_clear(seq_t*)`, `void seq_demo(seq_pat_t*)` (an original line written for this module, not a transcription of a record), `void seq_start(seq_t*, int from_top)` and `void seq_stop(seq_t*)`.
  - `void seq_clock(seq_t*)` counts one F8.
  - `int seq_block(seq_t*, uint32_t n, seq_ev_t *ev, int max)` fills `{uint16_t off; uint8_t gate, note, acc;}` events for a block of n frames, sorted by offset. Expect at most about 4 per block.
  - `uint32_t seq_pack(const seq_t*, uint8_t *rec)` and `int seq_unpack(seq_t*, const uint8_t *rec)`. Unpacking checks every field (key ≤ 12, octave ≤ 2, time ≤ 2, len 1..16) and returns non-zero on any bad value.
- `modules/acid1/acid1_module.c`: changed, still GPL-3.0-only. The changes:
  - a new `OUT_GAIN`;
  - `midi()`;
  - the panel: `HB_F_PANEL`, with the keys played by the module itself;
  - the write mode;
  - the sequencer area on the screen;
  - the new record;
  - `render()` split at event offsets.

  The header comment is rewritten to cover the new controls.
- `modules/acid1/sim/seq_int.txt`, `seq_ext.txt`, `seq_steps.txt`, `seq_write.txt`: new harness scripts (described under Steps). `sim/targets1.txt`, `targets2.txt`, `piece1.txt` and `piece2.txt` stay and must still run.
- `spec.toml`, `PLAN.md`: written by the dispatcher, not edited.

## The spec, point by point
- **cpu_worst_pct 35** (unchanged): the voice's cost is the same. The new costs are `seq_block` once per block (a few dozen operations) and at most about 3 calls to `ac_render` per block instead of 1, each with a small fixed overhead (the anti-aliasing biquad pass setup). Estimate: under +1 % of a block. Checked by `report.json`'s fm1-emu worst block, before and after step 3.
- **ram_kib 20**:
  - the patterns: 8 × 33 B ≈ 264 B;
  - the record buffer: about 184 B;
  - `seq_t`: about 40 B;
  - the event list: 8 × 4 B.

  Estimate: under 0.6 KiB added to round 1's figure, which `ac_voice_t` dominates (`xs` 4 KiB, `amp_buf` and `mono` 1 KiB each). Checked by `report.json`'s RAM.
- **flash_kib 80**: the sequencer is about 2-3 KiB, the write mode and screen about 4-6 KiB, and the strings and demo pattern under 0.5 KiB. Estimate: +7-10 KiB over round 1. Checked by `report.json`'s `.dock` size.
- **polyphony 1**: one `ac_voice_t`, as before.
- **design.engine / extras**: no change to `dsp/`. Checked by round 1's `sim/targets*.txt` and pieces 1-2 sounding the same apart from level (compare the `sim.wav` files at equal gain).
- **design.accent**:
  - MIDI and panel keys use `vel >= 100` → accent, as before.
  - A step with the accent bit goes to `ac_gate(..., acc=1, ...)` (velocity 127); a step without it goes with `acc=0` (velocity 90).

  Checked by `seq_steps.txt`: an accented step peaks ≥ 3 dB over a plain one.
- **design.sequencer**: the pitch of a step is `36 + 12*(oct-1) + key + transpose`, clamped to 0..127. The gate rules, evaluated at each step start:
  - **rest**: the gate goes down at offset 0 if it is up.
  - **tie**: nothing new; the note sounding goes on.
  - **note**: if the gate is already up (the previous step slid), call `ac_gate(1, note, acc, 0)`. The voice's auto-legato then glides with the CC 5 time and does not attack again. Otherwise the gate goes up as a new note.
  - **gate length**: the gate is held through the step's end if the step slides or the next step is a tie. Otherwise it goes down at half a step: INT `step_q16/2`, EXT the 3rd clock.
  - **pattern length**: 1-16, default 16. It is set on the sequencer page.

  Checked by `seq_steps.txt` with targets: slide, tie, rest and plain steps.
- **design.transport**:
  - PLAY (panel `HB_BTN_PLAY`) starts or stops.
  - FA starts from step 1, FB continues and FC stops, all in either source.
  - In INT, the tempo is 60-200 BPM (default 125) and F8 is ignored.
  - In EXT, a step starts on F8 #0 of each 6; after FA the first F8 plays step 1. More than 1 s without an F8 (frames counted in `render`) stops the sequencer.
  - Reading of "falls back to INT tempo display only": in EXT the screen shows "EXT" (the INT BPM greyed) and nothing plays without a clock. If the maintainer meant something else, the pull request says so.

  Checked by `seq_ext.txt`.
- **design.editing**:
  - REC enters or leaves write mode; entering stops the sequencer. ALGORITHM picks the pattern; SELECT moves the step cursor (this replaces ACCENT and TUNING only while in write mode).
  - Pitch pass: keys C4..C5 (keys 7..19) write the key, together with the OCT-/OCT+ toggles (DOWN/UP), ENV (accent) and LFO (slide), and move to the next step. Each key is also heard.
  - SEQ switches to the time pass: C4 / D4 / E4 = NOTE / TIE / REST, and the step moves on.
  - The screen shows the pass, the step number, the note name, DN/UP/ACC/SLD and the time.

  Outside write mode the keys play live: `53 + 12*oct + k`, with OCT-/OCT+ setting the octave and `hb_key0()` called in `draw()`. `hb_play_entry` is registered in `init`.

  Checked by `seq_write.txt` with `shot`s, and the fm1-emu panel key in the check.
- **design.editing, transpose**: a note-on while the sequencer runs (MIDI or a key, not in write mode) sets `transpose = note - 36` (kept to ±24). It does not go on the note stack. Note-offs are ignored for the transpose, and stopping resets it to 0. Checked by a `seq_int.txt` phase.
- **design.patterns**: everything lives in one settings record of ≤ 240 B, `magic "ACD2"`:
  - `v[9]`, tempo, src and current pattern;
  - `len[8]`;
  - `pitch[8][16]` (1 B each);
  - `time[8][16]` packed 4 to a byte (32 B).

  That is about 184 B in all. `H->save` runs from `draw()` when dirty, stopped, no note sounding, and more than 2 s after the last edit (as round 1). It also runs on leaving write mode under the same conditions. If `load` fails, the magic is wrong or `seq_unpack` fails, the knobs take their defaults and the patterns are cleared, with `seq_demo` in slot 1. Optional: if the new load fails, read round 1's 16-byte `ACD1` record for the knobs only.
- **design.startup**: `init` leaves `running = 0`, so nothing sounds until played. Checked by the behaviour levels and the fresh-init level `[[accept]]`.
- **controls** (CC 3, 5, 70, 71, 72, 74, 75, 76, 77): unchanged in `cc()`. `midi()` sends 0x80/0x90/0xB0 to `note()`/`cc()` and keeps CC 64, CC 120/123 and the AC_PROBE CC 119.
- **accept pitch A3 = 220 Hz ±5 c**: the voice and the MIDI path are unchanged; the sequencer is stopped. Checked by `report.json` `accept[0]`.
- **accept level −6 dBFS ±4 dB**: `OUT_GAIN = 8192 × 10^(8.9/20) ≈ 22 800` (the target: −14.9 dBFS measured with 8192). Measure, then correct once. The sample clamp to ±32767 stays, so the 4x full-scale rule cannot trip. Checked by `report.json` `accept[1]`, and levels 2-3 with no `wild` count.
- **target, step timing**: INT steps come from a Q16 frame accumulator, so there is no rounding drift. Onsets are rendered at their in-block offset (render splits `ac_render` at each event). Checked by `seq_steps.txt` (all plain accented notes, 64 steps) and a short analysis script under `build/` that finds attack onsets in `sim.wav` and checks spacing. Spacing must be 5294.1 ± 44 frames, and onset n must be within 44 frames of n × 5294.1. Measure in frames: the harness writes at 44 100 Hz but the module counts at 44 117.6 Hz (see Risks).
- **target, MIDI clock**: F8 comes in the audio interrupt just before `render()` (`HB_F_MIDI_RT`). `midi()` only counts it into `seq_t` and never touches the main-loop ring. The step starts at offset 0 of that render, so within 1 block. FC drops the gate at once. Checked by `seq_ext.txt` (`clk 100`, `clk 140`, `rt 252`, `rt 251`, `rt 250`).
- **target, slide/tie/rest**: as under design.sequencer. Checked by `seq_steps.txt`: no attack transient at a slide or tie (envelope does not rise again) and silence in a rest.
- **target, stop leaves nothing sounding**: stop calls `ac_gate(0, …)` and clears the slide; the voice releases. Checked by `seq_int.txt` and `seq_ext.txt`: the window 4 s after the stop must be below −60 dBFS.
- **target, patterns survive a power cycle**: the harness runs `init` only once. The builder writes a host-side driver under `build/` (not committed). It builds `acid1_module.c` + `seq.c` + `acid_voice.c` with gcc and a stub `hb_host_t` (a 240-byte `load`/`save`), and then:
  1. calls `init`, writes 8 different patterns through `ui()`, and calls `draw` after more than 2 s of fake `ms`;
  2. calls `release` then `init`;
  3. compares `seq_pack` output byte for byte;
  4. corrupts one byte of the stored record and checks that the patterns come back as empty plus the demo.
- **pieces**: `seq_int.txt` is piece 1 (`bd 12`, 8 bars = 15.36 s, CC 74 ramp 20 → 110, `bd 12`, 5 s tail). `seq_ext.txt` is piece 2. `piece1.txt` and `piece2.txt` stay as they are.

## Steps
1. **Level.** Set `OUT_GAIN` from the −14.9 dBFS measurement. Then: `check_module.py`; `accept[1]` must be within −10..−2 dBFS and `accept[0]` must still pass. Note round 1's RAM, `.dock` size and fm1-emu worst block from `report.json` as the baseline.
2. **`midi()` and the panel.** Make three changes:
   - Add `midi()` with `HB_F_SCREEN | HB_F_PANEL | HB_F_MIDI_RT`. Its RT branch is a stub for now.
   - Have the keys play live (`HB_EV_KEY_DOWN`/`UP` → `note()`), with OCT-/OCT+ for the octave and `hb_key0` in `draw()`.
   - Register `hb_play_entry`, and move ARP all-off and FX wave as before.

   Then: `check_module.py`. Levels 2-4 must pass, including fm1-emu's panel key sounding, and pieces 1-2 must sound as before.
3. **Engine and INT play.** Write `seq.c` (`seq_t`, demo pattern, INT accumulator, `seq_block`). PLAY starts and stops through new ring events `EV_PLAY`/`EV_STOP`. `render` splits at event offsets. Then: `hbsim.py modules/acid1 modules/acid1/sim/seq_int.txt`, and `check_module.py` (CPU against the baseline).
4. **Step semantics.** Add slide, tie, rest, accent, octave and gate length; write `sim/seq_steps.txt`, using a test pattern loaded by write-mode key events or, until then, the demo. Then: `hbsim.py` with it, plus the onset analysis in `build/`.
5. **EXT clock.** Add `seq_clock`, FA/FB/FC, the 1 s timeout and an INT/EXT toggle on the sequencer page (GLO). Write `sim/seq_ext.txt`: `clk 100`, `rt 250`, 8 s, `clk 140`, `rt 252`, `rt 251`, `rt 252`, `rt 250`, `clk 0` (to test the timeout), with a 5 s tail. Then: `hbsim.py` with it.
6. **Transpose.** Add the transpose while running. Then: add a phase to `seq_int.txt` (`on 48` while playing → up an octave, `off 48` → still transposed, stop → 0).
7. **Write mode and screen.** Add the pitch and time passes, the pattern and length controls, the step strip (16 boxes, the current step lit), INT/EXT and BPM, and the PLAY/REC LEDs. Write `sim/seq_write.txt`, which enters a pattern by `kd`/`ku`/`bd` and `shot`s each pass, then plays it. Then: `hbsim.py` with it (look at the shots) and `check_module.py`.
8. **Record.** Add the pack/unpack, save-when-silent and load/validate. Then: the `build/` persistence driver (write, release, init, compare; and corrupt → demo), plus `check_module.py` (fresh init: `accept[1]` unchanged).
9. **Full run.** Run `check_module.py`, all `sim/` scripts and round 1's target scripts. In the pull request, give each point above as measured, estimated or hardware-unverified, naming the command.

## Risks
- **The harness rate.** `hb_host_sim.c` renders at 44 100 Hz while the module counts steps at 44 117.6 Hz. Measured in milliseconds, 64 steps come out about 3 ms long, which looks like drift but is not. Measure in frames (5294.1 a step); the pull request says so.
- **`HB_F_PANEL` takes over the keys.** The host no longer plays them. If the module's key path is wrong, fm1-emu's "panel key sounds" check fails. Step 2 exists to catch this before the sequencer is in.
- **Splitting `ac_render`.** The voice computes the ladder every 2 samples, the wave per 16, and the anti-aliasing per section over a part. Odd part lengths must not click or cost more. Measure the fm1-emu worst block in step 3 against step 1's baseline. If it rises by more than about 2 points, align split points to even offsets (≤ 1 frame, 0.02 ms, well inside ±1 ms).
- **The record size.** 184 B fits the 240-byte record only packed as above. The fm1-dock host may load a record of another size differently from the harness, which needs an exact size. That is why the record is checked by magic plus field validation, never trusted.
- **Threads.** `midi()` RT runs in the interrupt and the rest in the main loop, so RT must not `post()`. Pattern bytes are written by the main loop and read by `render` one byte at a time. That is safe, but a step can be heard half-edited for one block; acceptable because write mode stops the sequencer.
- **The level.** The accent peak depends on the default resonance and env mod, so measure after the change and correct `OUT_GAIN` once. If −6 dBFS clips the behaviour run's resonant notes into the clamp, report the clip count rather than lower the target.
- **Flash.** The screen strings and the write-mode code are the largest additions. If `.dock` passes 70 KiB, shorten the strings before cutting features.

## Stop if
- `accept[1]` cannot be brought within −6 ±4 dBFS without changing the voice, or without clipping the behaviour run beyond the 4x rule.
- The fm1-emu worst block passes 35 % after step 3 and aligning the splits does not bring it back.
- The patterns and knobs cannot fit the 240-byte record. The only way out would be the 8 KiB bank, whose save stalls the sound for about 100 ms; the maintainer decides.
- A step's onset cannot be placed within ±1 ms without per-sample sequencer work in `render`, against the chip's rules.
- Any check would need a wider tolerance, a `config/` entry, or a change to `tools/`, `sdk/`, `tests/` or fm1-dock.
- The demo pattern turns out to match a published Roland or other commercial pattern: write a different one.
