# Plan: ACID1, round 4

## Approach
This round is all in the wrapper. The voice (`dsp/`, ATEK303/Open303) does not change. The sequencer engine (`seq.c`/`seq.h`) keeps round 3's patterns, songs, transport, clock and `ACD3` record. All the work is in `acid1_module.c`:
- The key LEDs move from keys 0..15 to the 16 lower-row keys (`STEP_KEY`).
- The keys get one meaning per page and state, and the LEDs show it.
- Button LEDs get three states (off, glow, lit), each sent only when it changes.
- The module's own `HB_SIM` LED log goes, because the harness's `sim-leds.txt` replaces it.
- Three review fixes: the SEL mode switch is applied in the interrupt after the stop, song write ignores MIDI Start/Continue (FA/FB), and `release()` turns everything off.

Two new scripts, `sim/leds_all.txt` and `sim/piece4.txt`, are added. Round 1-3 scripts that type into the write pages are remapped to the new keys, and their step logs must come out identical.

## Files
- `modules/acid1/module.cfg`: change only `version = 4`. Sources, includes, `cflags` (`-mcpu=r3 -mfprev1 -ffp-contract=off -Os`, the voice `-O2`) and `kind = module` stay as they are. Never commit `-DAC_PROBE`.
- `modules/acid1/dsp/*`: unchanged. The licences stay GPL-3.0-or-later, MIT and MPL-2.0.
- `modules/acid1/seq.c`, `seq.h`: unchanged. The mode switch is fixed in the wrapper (below), so `seq.h`'s comment "`mode` (the main loop's, while stopped)" stays true: the interrupt writes `mode` only in the same event that stops the sequencer. If the builder does touch them, they stay GPL-3.0-only.
- `modules/acid1/acid1_module.c` (GPL-3.0-only): changed in these places.
  - **New tables:**
    - `static const uint8_t STEP_KEY[16] = {0,2,4,6,7,9,11,12,14,16,18,19,21,23,24,26};`
    - `static int step_of_key(uint32_t k)`: the step 0..15, or -1 for an upper-row key.
    - The upper-row functions as named constants. Pitch pass: `K_DOWN 1` (F#3), `K_UP 3` (G#3), `K_ACC 20` (C#5), `K_SLD 22` (D#5). Time pass: `K_NOTE 1`, `K_TIE 3`, `K_REST 5`. Keys 5 and 25 do nothing in the pitch pass; 8..17 and 20..25 do nothing in the time pass.
  - **`key_down`**, one meaning per key on each page:
    - **Play page:** keys play notes, or transpose while the sequencer runs. Unchanged.
    - **SEQ page, EDIT not needed:** the first 8 step keys pick pattern 1-8 (`seq.next`) in PATTERN mode. The first 4 pick song 1-4 (`song_pick`) in SONG mode. Every other key does nothing. Notes are no longer played from this page.
    - **Pattern write, pitch pass, EDIT held:** the first 8 step keys pick the pattern to write (as ALGORITHM does). The cursor goes to 0, as on ALGORITHM.
    - **Pattern write, pitch pass, EDIT not held:**
      - keys 7..19 write the pitch, as before;
      - `K_DOWN` and `K_UP` toggle `woct`, as OCT-/OCT+ do;
      - `K_ACC` toggles `wacc` and `K_SLD` toggles `wsld`;
      - every other key does nothing. Steps are picked with SELECT only (the maintainer's answer).
    - **Pattern write, time pass, EDIT held:** the first 8 step keys pick the pattern, as in the pitch pass.
    - **Pattern write, time pass, EDIT not held:**
      - a step key moves `wcur` to that step, if it is under `len`; a step past the length does nothing;
      - `K_NOTE`, `K_TIE` and `K_REST` set the time at `wcur`, then call `w_next()`.
      - These replace C4, D4 and E4.
    - **Song write, EDIT not held:** the first 8 step keys write pattern 1-8 at `scur`. This is round 3's logic, with `k-7` replaced by the step index.
    - **Song write, EDIT held:** the first 4 step keys pick song 1-4, with `scur = 0`. EDIT + LFO still clears the song.
    - `key_up` releases only what `key_held` recorded. The toggles and choices never set it.
  - **`ui`, buttons:**
    - OCT-/OCT+ act only on the play page and in the pitch pass.
    - ENV/LFO act only in the pitch pass and in song write.
    - GLO acts only on the SEQ page.
    - SEL acts only on the SEQ page, and now posts `EV_MODE` instead of writing `seq.mode` itself (see the mode switch below).
    - In the time pass, OCT-/OCT+/ENV/LFO do nothing, so they do not leave toggles waiting for the next pitch pass.
  - **The mode switch** (review point 5):
    - Add `EV_MODE` to the event enum. `take()` handles `EV_MODE` as `seq_stop(&seq); seq.mode = b;`.
    - The main loop keeps `mode_want` (used for the screen and the SEQ page's key meaning until the event is taken, at most one block later).
    - Because the event goes through the ring, a PLAY pressed after SEL runs after the switch, and `do_step` never sees a mode change while `running` is 1.
    - Optional, and the PR says so if done: the same change for GLO's `src` (`EV_SRC`).
  - **`midi()`** (review point 4): FA and FB return without action while `VR(page) == PG_SONGW`. FC and F8 are unchanged.
  - **`lights()` is replaced by `btn_leds(running)`:**
    - It computes `uint8_t want[14]` from the page table under *The spec* and keeps a cache `btn_led[14]` (0xFF means unknown).
    - It calls `H->led(id, want)` only where the cache differs. It never touches `HB_BTN_HOME`. SAVE stays dark.
  - **`key_leds(running, pos)` becomes `keys_want()` + send:**
    - It fills `uint8_t want[27]` and keeps a cache `key_led[27]`.
    - The rules for what each key shows are under *The spec* (`design.step_keys` / `choose_keys` / `pitch_entry`).
    - The `#ifdef HB_SIM` "acid1 leds" log and the "release: all off" log are removed. `sim_step` and the header log stay: they are not LED logs.
  - **`draw(full)`:** a full redraw resets both caches to 0xFF.
  - **`release()`:** all 27 key LEDs and the 13 buttons the module drives go to 0 (HOME is not touched), and the caches are reset.
  - **The header comment:** rewritten for the new keys (time pass on the upper row, song-write keys, EDIT on the write pages, SEQ-page keys) and for the LEDs.
  - **The help lines:**
    - `"PITCH C4-C5 F#3 DN G#3 UP C#5 ACC D#5 SLD"` (or as short as fits);
    - `"STEP KEYS  F#3 NOTE G#3 TIE A#3 REST"`;
    - `"KEYS 1-8 PAT  EDIT+KEY SONG"`.
    - Check the widths with `H->text_w` under `HB_SIM`, as the header already is.
- `modules/acid1/sim/leds_all.txt`: new. A walk through every page and mode; see Steps 4-6.
- `modules/acid1/sim/piece4.txt`: new. Round 3's missing piece: the test song under MIDI clock at 100 then 140 BPM, with Stop, Continue, then Start. Start from `song_ext.txt`.
- Round 1-3 scripts:
  - Every script that enters data through the write pages is remapped:
    - time pass: `kd 7/9/11` → `kd 1/3/5`;
    - song write: `kd 7..14` → `kd 0 2 4 6 7 9 11 12`;
    - any `kd` on the SEQ page is replaced by its meaning now, or removed.
  - Likely affected: `seq_write.txt`, `seq_steps.txt`, `song_write.txt`, `song_int.txt`, `song_ext.txt`, `piece3.txt`, `leds.txt`. The builder greps all of `sim/*.txt` for `kd`.
  - Round 3's `leds.txt` is kept but superseded. Say so in its first comment line, or remove it, and say which in the PR.
- `spec.toml`, `PLAN.md`: the dispatcher's. Not edited.

## The spec, point by point
- **cpu_worst_pct 35:** `render()` gains nothing per frame. There is one more event kind in `take()`, and one compare in `midi()` for FA/FB. All LED work runs in `draw()` (main loop). Estimated change: under 0.1 %. Checked by the worst block in fm1-emu in `report.json`, against step 1's baseline.
- **ram_kib 20:** about +45 B, estimated: the caches (14 + 27 B), `mode_want`, and `key_led` growing from 16 to 27. Checked by RAM in `report.json`.
- **flash_kib 80:** about +1-1.5 KiB for the LED tables and logic, estimated. Removing the `HB_SIM` log saves nothing in the `.dock` (it was sim-only). Checked by the `.dock` size in `report.json`, against step 1.
- **polyphony 1, design.engine, controls (CC 3, 5, 70-72, 74-77), accept[0] (A3 220 Hz ±5 ct), accept[1] (-6 ±4 dBFS):** unchanged code paths. Checked by `report.json`'s accept entries, which must be equal to step 1's figures to 0.1 ct / 0.1 dB.
- **design.sequencer:** unchanged engine. Checked by diffing the `acid1 step f=… p=… n=…` lines that round 1-3 scripts print, baseline (step 1) against the final run. They must be identical, with the remapped scripts entering the same data.
- **design.step_keys and targets "steps on the white keys":**
  - Play page while running: read `pos` once, giving `p = pos>>8` and `s = pos&15`.
  - `STEP_KEY[s]` is lit (1). Steps `i < len` that are NOTE or TIE glow (2). Rests and steps past the length are dark (0).
  - All 11 upper-row keys are 0.
  - Time pass: the same over `wpat()`, with `wcur` lit.
  - Play page stopped: all keys 0.
  - Ties glow like notes, because a tie holds a note; the PR says so (review point 3).
  - Checked in `sim-leds.txt`: each step gives exactly one `K<n> 1` from the 16, and the previous one goes to 2 or 0.
  - Lateness: compare each `acid1 step f=` frame (in ms = f/44.1) with the `K… 1` line's ms. See Risks: the harness draws every 4 blocks.
  - A `shot` in the time pass after `kd 14` shows the cursor on step 9.
- **design.choose_keys and targets "pattern and song choice":**
  - The keys show the choice in four places:
    - **SEQ page, PATTERN mode:** `STEP_KEY[0..7]` glow, and `STEP_KEY[seq.next]` is lit.
    - **SEQ page, SONG mode:** `STEP_KEY[0..3]` glow, and `STEP_KEY[mode_want==SONG ? song_pick]` is lit.
    - **Pattern write, EDIT held:** the pattern 1-8.
    - **Song write:** EDIT held shows the song 1-4. Without EDIT, the keys show patterns 1-8 with the pattern at `scur` lit, or none lit at `+`.
  - **The clash the spec leaves to the builder:** the SEQ page keeps the choice while playing, so each key has one meaning there. The step display belongs to the play page. The PR says this.
  - Pattern write uses EDIT held for the choice, because its keys are steps or pitches. The PR says this too, as how "pattern write" meets the choice point without a clash.
  - In every state, ALGORITHM moves the lit key: `seq.next` or `song_pick`.
  - Checked in `leds_all.txt`: `enc 1 1` then `kd 4` (pattern 3), and the lit line moves each time.
- **design.pitch_entry and targets "pitch keys read apart":**
  - Pitch pass: keys 7..19 glow, and `7 + SEQ_KEY(pitch[wcur])` is lit.
  - The lower-row step keys outside the octave (0 2 4 6 21 23 24 26) are dark: they do nothing in this pass.
  - `K_DOWN`, `K_UP`, `K_ACC` and `K_SLD` glow, and are lit while `woct==0`, `woct==2`, `wacc` or `wsld` is set.
  - These are the toggles waiting for the step at the cursor. As before, they are cleared after each write. The PR says "set for the step" means this.
  - Time pass: `K_NOTE`, `K_TIE` and `K_REST` glow, and the cursor step's time is lit.
  - OCT-/OCT+/ENV/LFO mirror the same pitch-pass toggles.
  - Checked in `sim-leds.txt` (pitch pass): K7..K19 at 2 or 1, and K0, K2, K4, K6, K21… at 0.
- **design.buttons and targets "button LEDs per page and mode":** 0 is dark, 2 glows, 1 is lit. This table goes into the PR, and `btn_leds` implements exactly this:

  | Button | Play page | SEQ page | Write, pitch pass | Write, time pass | Song write |
  | --- | --- | --- | --- | --- | --- |
  | FX (saw/square) | 2, 1 on SQUARE | same | same | same | same |
  | ARP (all off, stop) | 2 | 2 | 2 | 2 | 2 |
  | PLAY | 2, 1 running | 2, 1 running | 2 | 2 | 2 |
  | REC | 2 | 2 | 1 | 1 | 1 |
  | SEQ | 2 | 1 | 2 (pass) | 1 (time pass) | 2 (back) |
  | SEL | 0 | 2, 1 SONG | 0 | 0 | 0 |
  | GLO | 0 | 2, 1 EXT | 0 | 0 | 0 |
  | OCT- / OCT+ | 2, 1 shifted | 0 | 2, 1 DN / UP set | 0 | 0 |
  | ENV / LFO | 0 | 0 | 2, 1 ACC / SLD set | 0 | 2 (insert / delete) |
  | EDIT | 2, 1 held (EXTRAS) | 0 | 2, 1 held (choice) | 2, 1 held | 2, 1 held (song, clear) |
  | SAVE | 0 | 0 | 0 | 0 | 0 |
  | HOME | not touched | | | | |

  In the play page, "running" includes a song playing. Checked by comparing `sim-leds.txt` of `leds_all.txt` with the table state by state. The phase names in the script give the states.
- **design.leds_rules:**
  - LEDs are set from `draw()` only, and only on a change.
  - They are sent again on `draw(1)`. All are off at `release()`.
  - Checked: no ` audio` and no ` bad` lines in `sim-leds.txt`, and the check's LED warnings in `report.json` are none. The last lines of the log, at the `end` time, show every lit or glowing id going to 0.
- **design.led_log:**
  - The harness's `sim-leds.txt` is the only LED record, so the module's `acid1 leds` log is removed.
  - The PR quotes the log of `hbsim.py modules/acid1 modules/acid1/sim/leds_all.txt --out build/hbsim`, one block per phase.
- **design.song_write_transport:** FA and FB are ignored in `PG_SONGW`. Checked in `leds_all.txt`: `rt 250` and `rt 251` while in song write give no `acid1 step` lines, and PLAY stays at 2.
- **design.mode_switch:** `EV_MODE` stops and switches in one `take()`. Checked in `leds_all.txt`: SEL while playing, then the step lines stop, with no step line in the other mode before PLAY. Also checked by reading the code: no main-loop write to `seq.mode` remains. `grep 'seq.mode =' acid1_module.c` must show only `take()`.
- **design.ties:** covered under step_keys above.
- **Pieces:**
  - **`leds_all.txt`** plays the demo song and a pattern and writes a step in both passes: see Steps.
  - **`piece4.txt`:** EXT clock, song 2 = 6-5-6-5 (pattern 5: 12 steps, all NOTE, an octave up; pattern 6: 16 steps, all NOTE, low).
    - It runs `clk 100`, `rt 250`, `clk 140` halfway, `rt 252`, `rt 251`, then later `rt 252`, `rt 250`.
    - Checked by `onsets.py --tol 256` on its `sim.wav`, and by its `acid1 step` lines: after `rt 251` the next `p=` and step continue the stopped entry; after `rt 250` it is `p=6.1`.
  - **Round 1-3 pieces:** rerun, and their step logs and `sim.json` peaks compared with step 1.
- **Round 1-3 targets** (accent threshold, decay, slide, resonance, tuning, panel key velocity 90, INT timing, song chaining and clock, power cycle, factory patterns, stop leaves nothing sounding):
  - Their scripts run again: `keys.txt`, `onsets.py` on `seq_steps`/`song_int`/`song_ext`, `power.txt`, `targets1/2.txt`.
  - `rec_test`: `cc -fsanitize=address,undefined -I modules/acid1 modules/acid1/sim/rec_test.c modules/acid1/seq.c -o build/rec_test`, in Docker `gcc:14` on a Mac.
  - Every figure must be unchanged from step 1.

## Steps
1. **Baseline.** Do this before any edit.
   - Run `check_module.py` on round 3 as it is. Note CPU, RAM, `.dock` size, accept[0]/[1] and the LED warnings.
   - Run every `sim/*.txt` with `hbsim.py`, keeping each output under `build/base/<script>`. `grep 'acid1 step'` each log into `build/base/<script>.steps`.
   - Run `rec_test`.
   - Then: `check_module.py`, `hbsim.py` on each script.
2. **The mode switch and the song-write transport.** Add `EV_MODE` and `mode_want`, and the FA/FB guard in `midi()`.
   - Then: `hbsim.py` with `song_int.txt` and `song_ext.txt`. Their step logs must be identical to the baseline.
   - Then `check_module.py`.
3. **Button LEDs.** Write `btn_leds()` from the table, with its cache. Remove `lights()`. Make `release()` turn the buttons off.
   - Write the first part of `sim/leds_all.txt`, with a `phase` line per state:
     - the play page stopped, `bd 12` playing, `bd 0` / `bd 1` OCT;
     - the SEQ page in PATTERN mode, INT, playing and stopped;
     - GLO to EXT, with `clk 125`, `rt 250`, `rt 252`, then back to INT with `clk 0`;
     - SEL to SONG, SEL back to PATTERN, and SEL while playing (point 5).
   - Then: `hbsim.py modules/acid1 modules/acid1/sim/leds_all.txt --out build/hbsim`. Check `sim-leds.txt` against the table, and that no line says ` audio` or ` bad`.
4. **Step keys on the lower row.** Write `STEP_KEY`, `keys_want()` for the play page while running and stopped, and `key_led[27]`. Remove the `HB_SIM` LED logs.
   - Extend `leds_all.txt`: the play page plays pattern 1 for 2 bars, then the demo song (SONG mode, song 1) for 4 bars on the play page.
   - Then: `hbsim.py … leds_all.txt`. Check one `K<n> 1` per step, no black key lit, and ties at 2. Measure the lateness against the `acid1 step` lines.
5. **The choice keys.** Write the SEQ-page key handling and LEDs (PATTERN 1-8, SONG 1-4) and song write (patterns 1-8; songs with EDIT held).
   - Remap `song_write.txt`, `song_int.txt` and `song_ext.txt`. Their step logs and `shot`s must match the baseline.
   - Extend `leds_all.txt`:
     - the SEQ page: `enc 1 1`, `kd 4`, the same in SONG mode, both playing and stopped;
     - song write: `kd` writes, `enc 0` moves, `bd 6` with `kd 2` picks song 2, `bu 6`;
     - ENV and LFO; `rt 250` and `rt 251` (ignored); `bd 13` out.
   - Then: `hbsim.py` with each, and `check_module.py`.
6. **Pattern write in both passes.** Write the pitch keys (glow, plus the step's pitch lit), the upper-row toggles, the time pass's step keys (cursor) and NOTE/TIE/REST, and EDIT held for the choice. Update the help lines and the header comment.
   - Remap `seq_write.txt`, `seq_steps.txt` and `piece3.txt`. Their step logs must match the baseline.
   - Extend `leds_all.txt`:
     - pitch pass: `enc 0 3`; `kd 1`; `kd 20`; `kd 22`; `kd 9`; `bd 0` and `bd 4` (the same toggles from buttons); `bd 6` with `kd 2` picks pattern 2, `bu 6`;
     - time pass: `bd 11`; `kd 14` (cursor to step 9); `kd 3` (TIE); `kd 5` (REST); `kd 1` (NOTE); a `shot`;
     - `bd 13` back to play, then `end` (release).
   - Then: `hbsim.py … leds_all.txt`, `hbsim.py … seq_write.txt`, and `check_module.py`.
7. **`sim/piece4.txt`.** Write it, then run `hbsim.py`, then `onsets.py build/hbsim/…/sim.wav --bpm 100 --bpm2 140 --at-ms T --tol 256`, keeping its output under `build/`.
8. **Everything again.**
   - Every round 1-3 script and piece: diff the step logs against step 1, and compare `sim.json` peaks.
   - `onsets.py` on `seq_steps`, `song_int` and `song_ext`; `rec_test`; `keys.txt`.
   - The final `check_module.py`.
   - The PR includes:
     - the button table;
     - the `sim-leds.txt` of `leds_all.txt`, a block per phase, with its command;
     - the clash choices (the SEQ page shows the choice; EDIT on the write pages);
     - ties glow like notes;
     - the toggle meaning ("set for the step" = the toggles waiting for the step at the cursor);
     - each claim marked as measured, estimated or hardware-unverified.

## Risks
- **"At most one block late."** `hb_host_sim.c` calls `draw()` every 4 blocks (about 23 ms), so the harness log can show LEDs up to about 4 blocks after the step. A module cannot do better without setting LEDs from `render()`, which the rules forbid.
  - Measure the lateness (the `acid1 step` ms against the `K… 1` ms) and report the worst case.
  - Read how often the real host's main loop calls `draw()` in `$FM1_DOCK/firmware/dock/`, and say so in the PR as estimated.
  - If the maintainer's tolerance means one 256-frame block in the harness, see *Stop if*.
- **Remapping the old scripts.** If a script's data entry is remapped wrongly, the step log changes and could be mistaken for an engine change. The step-1 baseline diffs catch it. Fix the script, never `seq.c`.
- **Song write changes for the player.** The keys move from C4..G4 to the first 8 white keys, the song choice moves to EDIT + key, and the time pass moves to the upper row. Round 3's PR screenshots and help lines go stale; the PR lists the changes.
- **Help-line width.** The new pitch-pass help may not fit in 232 px at font 1. Measure it with `text_w` under `HB_SIM`. If it is too wide, abbreviate (`DN UP ACC SLD on F#3 G#3 C#5 D#5`).
- **The cost of LED sends.** A full redraw sends 40 LEDs once, and in steady play about 2 per step. This is main-loop only, so the CPU gate is not touched.

## Stop if
- The step lateness can only meet the target by setting LEDs from `render()` or a realtime `midi()`, or by changing the harness's draw rate in `sdk/`. Report the measured lateness and stop for the maintainer's decision.
- accept[0], accept[1], the CPU (35 %), RAM (20 KiB) or flash (80 KiB) fail, or a round 1-3 target figure changes, and the only fix is a budget, a tolerance, or `dsp/` or `seq.c`'s engine.
- A remapped round 1-3 script cannot give an identical step log. That would mean the behaviour changed; report the diff.
- Meeting "one meaning per key" needs a choice the spec does not leave to the builder, beyond the two named here (the SEQ page keeps the choice while playing; EDIT held for the choice on the write pages). Ask rather than invent.
- Recording the LEDs would need anything beyond the harness's own `sim-leds.txt`: no change to `sdk/` or `tools/`.
