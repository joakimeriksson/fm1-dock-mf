# Plan: KITBOX

## Approach
Milestone 2 builds on what milestone 1 left in `modules/kitbox/`. It keeps the engine/wrapper split (`kb_engine.c` holds plain C with no host calls; `kb_module.c` holds `hb_module_t`, the black keys and the screen) and adds four things:
- **The last six voices:** low, mid and high tom, rim, cowbell and cymbal. They go into the existing `strike()` and `kb_render()` switch, in the slots that already exist (`KB_S_LT` … `KB_S_COW`).
- **Accent** on every voice: velocity ≥ 100 adds a fixed gain and a brighter strike.
- **Four constant kits** (`kb_kit_t`), loaded by program change 0-3 and by the PRESETS encoder.
- **The metal bank widened:** it now feeds the cymbal and the cowbell as well as the hats.

Nothing is ported this round beyond what milestone 1 already adapted from `$FM1_DOCK/modules/robodrums` (GPL-3.0-only). The new voices are written from the papers the spec names. No new source file is needed.

## Files
- `modules/kitbox/module.cfg`: unchanged (`-O2 -std=c11`, `kind = module`, no FPU flags). Bump `version = 2`.
- `modules/kitbox/kb_engine.h` (GPL-3.0-only, header as now). Changes:
  - drop `KB_BUILT`, or set it to `(1u << KB_INSTR) - 1`;
  - add `trig_acc` beside `trig_vel`, or pack the accent into bit 7 of `trig_vel`;
  - add `uint8_t kit_no` to `kb_t`;
  - declare `void kb_load_kit(kb_t *d, uint32_t n)`, `#define KB_N_KITS 4`, and `extern const char *const KB_KIT_NAME[4]`.
  - `kb_voice_t` already has every field the new voices need (`ph/inc0/ph2/inc2`, `bend`, `amp/amp2`, `namp`, `f`, `ff/fd`, `lp/k_lp`, `click`). Add nothing unless a voice proves it needs a field.
- `modules/kitbox/kb_engine.c` (GPL-3.0-only, header as now, with the papers cited beside each new constant). New parts:
  - `static const kb_kit_t KITS[4]` (808, 909, HYBRID, TIGHT; 4 × 68 B in flash) and `kb_load_kit()`, which copies one into `d->kit`;
  - `kb_init()` loads HYBRID (see *The spec*, kits);
  - `strike(d, ins, vel, acc)` gets cases `KB_LT/KB_MT/KB_HT`, `KB_RIM`, `KB_COW` and `KB_CYM`, plus the accent's brightening in every case;
  - `kb_render()` gets render cases for slots `KB_S_LT`, `KB_S_MT`, `KB_S_HT` (one shared tom body), `KB_S_RIM`, `KB_S_CYM` and `KB_S_COW`, and runs the metal bank while the hat, cymbal or cowbell sounds;
  - `VG[][]` gets the gains of the new slots, calibrated by measurement.
- `modules/kitbox/kb_module.c` (GPL-3.0-only, header as now; update the comment block to milestone 2). Changes:
  - `midi()` gains `case 0xC0:` for d1 < 4 → `kb_load_kit`;
  - `ui()` gains `HB_EV_ENC` / `HB_ENC_PRESETS` (as `rd_module.c:217`), a delta clamped to 0-3;
  - every black key strikes and selects its voice, and all 11 glow;
  - the screen's header names the kit;
  - `note_on` passes velocity as before; the engine decides the accent.
- `modules/kitbox/sim/kit.txt`: rewritten as the spec's piece. Every GM note (35-51, 56, 57) once at velocity 127 and once at 60, 600 ms apart, first after `pc 0` (808), then after `pc 1` (909).
- `modules/kitbox/sim/leds.txt`: extended. After init, all 11 black keys should read 2, with the kick's key 1 at 1. `kd 20` (HT) then makes K20 read 1 and K1 read 2.
- `modules/kitbox/catalog.json`: updated (see *The card*).
- `spec.toml`, `PLAN.md`: the dispatcher's; not edited.

## The spec, point by point

### Budgets
- **`cpu_worst_pct = 25`.** There are 10 slots, each skipped while inactive.
  - Per-frame cost when all are struck (estimated from the code's operations): 3 toms at about one kick each (sin, three Q30 multiplies; 909 adds a noise SVF), the rim at about half a kick, the cymbal at about one hat (SVF plus one-pole), the cowbell at about one hat. The metal bank is computed once and shared.
  - In total about 2-2.3× milestone 1's worst case of kick + snare + clap + hat.
  - Read milestone 1's `report.json` emu figure first. If it is ≤ 10 %, the estimate is ≤ 23 %.
  - The gate checks the session's chord (36 38 39 42), so it barely moves. The all-11 target is the real load. Checked by: `check_module.py` emu worst block; see *Risks* for the all-11 figure.
- **`ram_kib = 24`.** `kb_t` holds about 68 B of kit plus 10 × about 110 B of voices plus about 150 B of requests, so about 1.4 KiB. The wrapper adds about 100 B. Estimated under 2 KiB. Checked by: `report.json` RAM.
- **`flash_kib = 64`.** The code grows by about 3-4 KiB of Thumb (estimated) and the kits add 272 B. Expect about 15-20 KiB in total. Checked by: `report.json` `.dock` size.
- **`polyphony = 11`.** There are 11 instruments in 10 slots: the hats share one, as the spec says. Striking a slot again restarts it (`strike` resets its state). Checked by: the harness's 16-note steal test and the 8-note chord, with no stuck note.

### Milestone 1's checks (must still pass; accent and kits put them at risk)
- **Kick, snare, clap and CH levels at velocity 127.** These hits are now accented. They come out +4 dB over milestone 1's unaccented 127, plus the brightening.
  - Re-measure first, then recalibrate `VG[][]` so each accented peak sits near the middle of its window: kick about −7, snare about −8, clap about −9, CH about −13 dBFS.
  - Check under `pc 1` and `pc 2` too, since the 909 kit changes modes.
  - Checked by: the accept lines in `report.json`.
- **Choke ≤ 300 ms and open ≥ 400 ms.** Accent adds about 4 dB, which takes the CH a few ms longer to reach −60 dBFS (CH t60 is about 110 ms at DECAY 50). No change to the choke itself. Checked by: the accepts `choke` and `open`.
- **Session `note = 36`, `chord = [36, 38, 39, 42]`, `key = 1`.** Unchanged paths. The panel key strikes at velocity 99, so it is never accented.

### This milestone's accept checks
- **Low tom −14…−3, rim −18…−3, cowbell −18…−3, cymbal −20…−6 at velocity 127 (accented).** Set each new slot's `VG` so it peaks at about the window's middle: LT about −8, rim about −10, cowbell about −10, cymbal about −13. Checked by: each accept's `peak_dbfs`. Calibrate first with `hbsim.py` on `build/kb/new.txt`, which strikes 37, 41, 45, 48, 49 and 56 at 127, 1 s apart, each in its own phase.
- **Snare at velocity 40 ≤ −16.**
  - At velocity 40 there is no accent, and the linear level is 20·log10(40/127) = −10.0 dB under an unaccented 127.
  - An accented 127 sits about 4.0 dB over the unaccented one, so velocity 40 is about 14 dB under the accented hit.
  - With the snare at −8 accented, velocity 40 is about −22.
  - Checked by: the accept. Keep the accented snare at or below −10 + 14 = −4 so this holds; it does with margin.
- **909 kit kick (`pc 1`) at 127: −12…−3.** The 909 kick is milestone 1's voice; `VG[KICK][1]` is calibrated with the accent on. Checked by: the accept.
- **TIGHT kit (`pc 3`) kick quiet ≤ 600 ms.**
  - TIGHT's kick is 808 with DECAY 20: `expo(150, 1500, 20)` = about 240 ms to −60 dB of its own peak.
  - From about −8 dBFS that reaches −60 dBFS in about 210 ms. The low-pass and the click die sooner.
  - Even accented, about 350 ms of margin.
  - Checked by: the accept `quiet_after_ms`.

### Targets
- **`[[targets]]` CPU, all 11 struck: about 20 % (≤ 25).** fm1-emu in the check plays only the session (note, chord, key), so all 11 cannot be measured there unless the check's emu run allows another chord.
  - Report the gated chord's figure as *measured*.
  - Report the all-11 figure as *estimated* from the per-voice costs above, scaled from milestone 1's measured figure.
  - In `hbsim.py` the CPU cannot be read; use it only for correctness of all 11 at once (`build/kb/all11.txt`: all 11 struck in one ms, then 3 s).
- **Metal voices near 205, 304, 370, 523, 540 and 800 Hz (cowbell 540 and 800), ±5 %.** These are `METAL_HZ[]`, already set; the cowbell reads `mph[4]` and `mph[5]`. Checked by: a one-off FFT of the cowbell phase of `build/hbsim/sim.wav`, with its script under `build/`, quoted as *measured*.
- **Accent: 4-6 dB over the same hit at velocity 99 (±1 dB), and brighter.**
  - Gain: `vg = vel·(Q16/127)`, times `ACC = 103 872` (Q16, +4.0 dB) when vel ≥ 100.
  - So velocity 100 accented is +4.1 dB over 99, and 127 accented is +6.2 dB over 99. Velocity stays linear inside both ranges, as `midi_map` says.
  - Brighter, in `strike()` (constants estimated, set by ear):
    - 808 kick: click ×1.5 and tone low-pass up an octave.
    - 909 kick: sweep from 5× instead of 4× (`bend = inc0*4`).
    - Snare: SNAPPY noise ×1.4.
    - Clap: band-pass ×1.15.
    - Hats and cymbal: SVF `fd` ×0.85 (less damped, more ring) and +500 Hz.
    - Toms: bend +1 semitone.
    - Rim: click ×1.5.
    - Cowbell: fast stage ×1.3.
  - Checked by: `hbsim.py` with `build/kb/accent.txt`, which plays the snare, the kick and the CH each at 99, 100 and 127 in separate phases. Read the peaks from `sim.json`, and give the dB differences as *measured* in the pull request.
  - The accent target is ±1 dB around 4-6. 127 at +6.2 is inside that. If kk_out's tanh compresses the 127 hit under +4 − 1, lower `VG` rather than the accent.
- **The kits, by ear.** These go to the maintainer through `sim/kit.txt` and `sim/perform`'s later kit run. This round's pull request names it *hardware-unverified*, to be listened to.

### Design
- **`[design] voices`, the new ones:**
  - **Toms (LT, MT, HT; one render body, three slots).**
    - 808: a decaying sine (the bridged-T pinged, as the kick) with a pitch drop of +2 semitones, τ 8 ms. Tune ranges LT 70-110, MT 105-165, HT 150-240 Hz (defaults about 88, 130 and 190 Hz; estimates in the 808's range, set by ear). DECAY gives t60 150-900 ms (808) or 120-700 ms (909).
    - 909: a +4-semitone drop with τ 15 ms, plus noise low-passed by the SVF at about 2× the tone's pitch. The noise's level is TONE, its decay τ about 30 ms.
  - **Rim.**
    - 808: a short high resonator, a sine at about 1.7 kHz (TUNE 1.2-2.4 kHz), with a t60 of 15-60 ms (DECAY) and a click.
    - 909: brighter, with a second sine at ×2.3 (`ph2`/`amp2`) and a 3 ms burst of high-passed noise.
  - **Cowbell (no 808/909 difference; the spec's list leaves it out).**
    - Squares 4 and 5 of the bank (540 and 800 Hz), summed, through an SVF band-pass at 0.8-2.5 kHz (TONE, Q about 2).
    - Two-stage level: `amp` from 0.6, τ 10 ms (the strike), plus `amp2` from 0.4, t60 250-900 ms (DECAY). The output is `y·(amp + amp2)`.
  - **Cymbal.**
    - 808: the six squares' plain sum through an SVF band-pass at 3.5-6 kHz (TUNE; lower than the hats'), then a one-pole high-pass at 2.5 kHz. Its t60 is 800-3500 ms (DECAY). TONE is the damping (wider band, darker).
    - 909: the ring-modulated sum plus 20 % noise, +2 kHz, and `fd` ×0.7 (brighter and more metallic).
    - Cited as Werner et al. ICMC 2014 (the bank and bands; the values are estimates in its spirit).
  - **Metal bank in `kb_render`.** It runs while `vo[KB_S_HAT]`, `vo[KB_S_CYM]` or `vo[KB_S_COW]` is active. Compute the bit word `b` once, then both sums:
    - `m808 = (2·popcount(b) − 6)·Q20/8`;
    - `m909 = (that + the XOR pairs)·Q20/12 + nz/5`.
    - The hat and the cymbal each pick theirs by their own `mode`, and the cowbell builds its own from bits 4 and 5.
    - This replaces the hat-only branch without changing the hat's sound (same formulas).
- **`[design] mode_808_909`.** CC 24 already sets `mode` per instrument; the new voices read it at strike. The cowbell ignores it. Checked by: `sim/kit.txt` (`pc 0` vs `pc 1`).
- **`[design] midi_map`.** The `GM[]` table already maps 37, 41, 43, 45, 47, 48, 50, 49, 51, 56 and 57. Removing the `KB_BUILT` gate in `kb_hit` makes them all sound. Note off is still ignored. Checked by: `sim/kit.txt` in `sim.json`, where every note's phase has a peak and the harness finds no stuck note.
- **`[design] accent`.** As in the targets above: `kb_hit(d, ins, vel)` records vel, and `strike()` derives `acc = vel >= 100`. The step accent and the 909's global accent level are milestones 3 and 4. Keep `ACC` as one named constant so milestone 4 can make it a kit-level setting without tearing anything down.
- **`[design] kits`.**
  - `KITS[0]` 808: every voice mode 0, defaults 50/50/50/80.
  - `KITS[1]` 909: every voice mode 1.
  - `KITS[2]` HYBRID: modes 0 for kick, toms, rim and cymbal; 1 for snare, clap, CH and OH.
  - `KITS[3]` TIGHT:
    - kick 808 with DECAY 20;
    - snare, clap and toms with DECAY about 25;
    - OH with DECAY 25 and cymbal with DECAY 10 (the cymbal cut);
    - every level about 65 (about −1.8 dB under 80);
    - 909 hats, 808 toms.
  - Program change 0-3, or the PRESETS encoder (delta, clamped 0-3), copies the kit into `kb.kit`. CC 20-24 then edit `kb.kit`, the playing kit, as the spec says. The edits are lost on the next program change; saving is milestone 5.
  - `kb_init` loads HYBRID: it matches the design's default (kick 808, snare and hats 909). This changes the clap's default from milestone 1's 808 to 909; say so in the pull request.
  - The kit's name (`"808"`, `"909"`, `"HYBRID"`, `"TIGHT"`) goes in `kit.name`, shown by `kk_head`.
  - Checked by: the 909 and TIGHT accepts, and `sim/kit.txt`.
- **`[design] controls`, this round.**
  - Add program change.
  - CC 16 0-10 and CC 20-24 now reach every voice.
  - CC 7, CC 64 (ignored) and CC 120/123 are unchanged.
  - CC 25-30 wait for their milestones.
  - Checked by: `build/kb/cc.txt` from milestone 1, extended to all 11 voices (select, strike, CC 24 127, strike, DECAY and TONE at 0 and at 127). Every peak must stay under −3 dBFS, with no stuck note and no UBSan line.
- **`[design] panel`, this round.**
  - The black keys only: all 11 strike at velocity 99 (never an accent) and select their voice.
  - The white keys, K1-K4, PLAY, ENV, FX and SEQ stay milestone 3's.
  - The PRESETS encoder steps the kit.

### The LEDs (`docs/panel.md`; from `draw()` only, on change, via `shown[]`)
- All 11 black keys (1 3 5 8 10 13 15 17 20 22 25) glow (2), and the selected voice's key is lit (1). These are the spec's states.
- White keys and buttons are off: nothing on them does anything yet. PRESETS is an encoder and has no LED.
- `release()` turns off every LED that is on (unchanged).
- Checked by: `hbsim.py` with `sim/leds.txt`. In `build/hbsim/sim-leds.txt`:
  - after init, K1 is 1 and K3 … K25 are 2;
  - after `kd 20`, K20 is 1 and K1 is 2;
  - after `cc 16 10`, K25 is 1.

### The card (`catalog.json`, `docs/catalog.md`)
- **Its one point is unchanged:** an 808/909-style drum machine whose every voice is synthesized, each switchable between the two machines.
- **`description` (140-200 characters):** now "eleven voices … four kits". For example: "An 808 and 909 style drum machine, every voice synthesized: eleven voices from kick to cowbell, each switchable between the two machines, with accent and four kits." Count the characters.
- **`more`:** list all 11 voices and their GM notes. Add the accent (velocity 100 or more) and the four kits by program change 0-3 or PRESETS, and say that editing a voice edits the playing kit. The step sequencer is still "in a later version".
- **`voices`:** `"11 drum voices"`.
- **`save`:** unchanged in sense ("nothing is saved yet"); keep it within the page's length.
- Checked by: the card check in `report.json`.

## Steps
1. **Measure the start point.** Run `check_module.py` on the untouched module. Record milestone 1's peaks and its emu worst block from `report.json`; they are the base of the CPU estimate.
2. **Accent.**
   - Add `ACC` and `acc` in `strike()`: the gain plus the brightening on the five built voices.
   - Remove the `KB_BUILT` gate, but leave the new instruments' `strike` cases as `default: return` until each is written.
   - Run `hbsim.py` with `build/kb/accent.txt` (above), then recalibrate `VG` for the kick, snare, clap and hats.
   - Then run `check_module.py`: milestone 1's accepts and the snare at velocity 40.
3. **Kits.**
   - Add `KITS[4]`, `kb_load_kit`, and the init load (HYBRID).
   - Add `0xC0` in `midi()` and PRESETS in `ui()`.
   - Run `hbsim.py` with `build/kb/pc.txt`: `pc 0`…`pc 3`, each followed by 36, 38 and 42 at 127. Confirm that `pc` reaches `midi()` (the kick's sound changes between `pc 0` and `pc 1`).
   - Then run `check_module.py`: the 909 and TIGHT accepts.
4. **Toms (one body, three slots, 808 and 909).** Run `hbsim.py` with `build/kb/new.txt` restricted to 41, 45 and 48, both modes, and calibrate `VG` for the toms. Then run `check_module.py`.
5. **Rim (808 and 909).** Same as step 4, with note 37.
6. **The metal bank shared, then the cowbell and the cymbal (808 and 909).**
   - Run `hbsim.py` with `build/kb/new.txt` (56, 49) and with `cc.txt`. Confirm that the hats' peaks did not move (within 0.2 dB of step 2).
   - Measure the cowbell's 540/800 Hz from `sim.wav` (a one-off script under `build/`).
   - Then run `check_module.py`.
7. **All 11 at once.**
   - Run `hbsim.py` with `build/kb/all11.txt`: no sample beyond full scale, no UBSan line, every voice quiet in time.
   - Run `check_module.py` for the emu worst block.
   - Write the all-11 CPU estimate in the pull request.
8. **Panel and screen.** All 11 black keys and the kit name on the screen. Run `hbsim.py` with `sim/leds.txt` and read `sim-leds.txt`.
9. **Pieces and card.**
   - Rewrite `sim/kit.txt` and run it (`hbsim.py modules/kitbox modules/kitbox/sim/kit.txt`).
   - Update `catalog.json`.
   - Run the full `check_module.py`.
   - The pull request quotes:
     - every accept value (*measured*, from `report.json`);
     - the accent dB differences and the metal frequencies (*measured*, by the named scripts);
     - the all-11 CPU figure (*estimated*);
     - "hardware-unverified".

## Risks
- **Headroom after the accent.**
  - Every velocity-127 accept is now accented, so the hits are +4 dB louder than milestone 1 measured.
  - Hitting the windows' maxima (−3, or −6 for the hats and cymbal) through `kk_out`'s tanh is the likeliest failure. Recalibrate `VG` in step 2, before anything new is added.
  - The snare's window is the tightest pair: the accented hit must be ≥ −14 and velocity 40 ≤ −16. The 14 dB between them leaves room only if the accented snare is ≤ −4, so aim at −8.
- **The accent target's reading.** "The same hit at velocity 99" is read here as velocity 100…127 accented against 99, which gives +4.1…+6.2 dB. If the maintainer means only 127 against 99 at +5, `ACC` would be +2.8 dB. That is one constant and would change no accept; the measured figures in the pull request let them judge.
- **CPU with all 11.** The estimate is 2-2.3× milestone 1. If milestone 1 measured over about 11 %, the all-11 figure may pass the 20 % target and approach 25.
  - First levers: run the cymbal's and cowbell's SVF only while active (already the case); compute the 909 ring sum only if a 909 metal voice sounds; use one shared tom body without a per-frame `switch` on mode.
  - The gate itself (the session chord) is unlikely to fail.
- **The cymbal's long tail.** With a t60 up to 3.5 s it is the slowest voice to stop. The harness's sixteen-note test and the "quiet 4 s later or falling 3 dB/s" rule allow it, and the spec's cymbal accept has no time. Keep the cymbal's DECAY range at most about 3.5 s.
- **Clap default change.** HYBRID makes the default clap 909, where milestone 1 used 808. That is within the spec (the default names only the kick, snare and hats), but the maintainer heard the 808 clap; say so.
- **`pc` in the harness.** If `hb_host_sim.c` sends program change other than through `midi()` (status 0xC0), check how it is delivered before step 3, and handle it in that entry point.
- **Commits later milestones to:**
  - `strike(d, ins, vel, acc)` is the one entry for a strike. Milestone 3's step accent and milestone 4's flam (a softer second hit) call it with their own `vel`/`acc`.
  - `kb.kit` is the playing kit, copied from `KITS[]`. Milestone 5 saves `kb.kit` (68 B) beside the patterns.
  - `ACC` becomes milestone 4's 909 global accent level.
  - The PRESETS encoder is the kit's.

## Stop if
- An accept window (velocity 127 accented) cannot be met together with the snare at velocity 40 ≤ −16 and an accent of at least 3 dB (the target's 4 − 1). Report the measured peaks; do not move a tolerance or change the session.
- The all-11 load drives the session's emu worst block over 25 %, and the levers above do not bring it back without dropping a voice.
- TIGHT's kick cannot be quiet within 600 ms while still sounding like a kick (DECAY at 0 still too long), or the cymbal cannot meet −20…−6 with a tail that stops under the harness's stuck-note rule.
- A voice would need float, a 64-bit division, or any ROM, sample or factory data.
