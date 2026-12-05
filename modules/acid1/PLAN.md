# Plan: ACID1

## Approach
ACID1 is a monophonic TB-303-style bass voice. It uses the ATEK303 voice (`$FM1_DOCK/modules/atek303/atek303/dsp/atek_voice.c`, which is Open303 plus ATEK's oscillator, diode ladder and analog extras) and ATEK303's `fastmath.h`. A new eminent-style wrapper, `hb_module_t`, sits on top of it. From the voice we keep the 303 itself: the saw/square oscillator, the diode ladder, the Open303 envelopes, accent, slide, 4x oversampling with the 6-biquad anti-alias filter and the fixed post-filters. We leave out ATEK's extra oscillator layer, its pattern generator, fx, UI, fonts and presets. These parts are new:
- a ±12-semitone tuning control;
- Open303's 200–2000 ms decay range;
- one `extras` amount (CC 77) that scales drift, DAC error, OTA saturation and output saturation, with 0 meaning clean;
- parameter smoothing against zipper noise;
- a MIDI note stack with legato slide and CC64/CC123 handling;
- an event queue, so the voice is touched only from `render()`.

## Files
- `modules/acid1/module.cfg`:
  - `name = ACID1`, `version = 1`, `kind = module`
  - `sources = acid1_module.c dsp/acid_voice.c`, `includes = dsp`
  - `cflags = -mcpu=r3 -mfprev1 -ffp-contract=off -Os`, and `cflags dsp/acid_voice.c = -O2` (the per-file form that atek303's `module.cfg` uses)
  - no `-I` paths in `cflags`
- `modules/acid1/dsp/acid_voice.h`, `dsp/acid_voice.c`: ported from `$FM1_DOCK/modules/atek303/atek303/dsp/atek_voice.{h,c}`.
  - Licence: GPL-3.0-or-later (Animatek), with the Open303 parts under MIT (Robin Schmidt).
  - Header: keep `SPDX-License-Identifier: GPL-3.0-or-later` and both copyright lines. Add a line: "ported from animatek/FM1-Animatek 564b7a0 as carried in fm1-dock modules/atek303 (fm1-dock commit <hash>); changes: see below".
  - Rename the prefix `at_` → `ac_` (optional; keep the C++ names in the comments).
- `modules/acid1/dsp/LICENSE-open303.txt`: copied unchanged from `atek303/dsp/LICENSE-open303.txt`. The MIT licence requires the notice to travel with the code.
- `modules/acid1/dsp/fastmath.h`: copied unchanged from `atek303/atek303/fastmath.h`.
  - Licence: **MPL-2.0** (Charles Vestal). Keep its header as is.
  - MPL-2.0 §3.3 allows combining it with GPL code (its header has no "Incompatible With Secondary Licenses" notice). The PR must say so, because the spec's `licence` line does not name this file.
- `modules/acid1/acid1_module.c`: new, `SPDX-License-Identifier: GPL-3.0-only`. It holds:
  - the descriptor, `init`/`release`/`note`/`cc`/`midi`/`render`/`ui`/`draw`;
  - the event ring;
  - the note stack;
  - the CC → parameter map;
  - the panel and the screen (the eminent pattern).
- `modules/acid1/sim/*.txt`: the builder's own `hbsim.py` scripts (listed under *Steps*). The output always goes under `build/`.
- `spec.toml` and `PLAN.md`: written by the dispatcher; never edited.

## The voice: what changes from `atek_voice.c`
- **Remove:**
  - the extra layer: `osc_sample_layer`, `white_noise`, `pink_noise`, `OSC_LIST`, `AT_OSC_NAME`, `at_osc_index`, `layer_apply`, the `l_*`, `ph2`, `ph_sin` and `pink*` fields;
  - `at_option` and its tables (keep the defaults as constants);
  - `unit_seed` (fixed at 0).

  `osc_sample()` stays the only oscillator.
- **Waveform (CC 70):** below 64 is saw, 64 and above is square. `blend` moves toward 0 or 1 in a ramp of about 2 ms, stepped in `update_params`, so a switch during a held note doesn't click. The default is **saw**: the pitch `[[accept]]` doesn't send CC 70 and expects a saw (ATEK's default is square, so this changes).
- **Tuning (CC 3):** the reference is fixed at A4 = 440 Hz, plus `tune_st` in −12…+12 semitones:
  ```c
  tune_st = val < 64 ? (val - 64) * 12 / 64.f : (val - 64) * 12 / 63.f;
  ```
  CC 3 = 64 gives exactly 0. This replaces ATEK's `tuning = 400 + 80*param`, which is only about ±1.6 semitones and would miss the target. Store the target note as a float. `update_params` recomputes `osc_freq` from `note + tune_st`, so turning the tuning knob moves a held note.
- **Decay (CC 72):** `decay_tau` gives tau 200…2000 ms, log-spaced (`200 * 10^knob`), as Open303's `normalDecay` does. Accented notes use `accent_decay` = tau 200 ms. ATEK's values (T to −20 dB, 200–2500 ms, which is tau 87–1086 ms) would miss both targets.
- **Extras (CC 77):** a float `xk = 2 * val / 127`, so the default CC 77 = 64 gives about 1.0, ATEK's "circuit" model. It replaces the `drift` index:
  - cutoff drift `0.015 * xk`;
  - DAC error `1.5 * xk` cents;
  - drift `1.5 * xk` cents;
  - `ota = 0.6 / xk`;
  - `sat = 7.0 / xk`.

  With `xk == 0`, `ota = sat = 0` (their branches are skipped), there is no drift and no DAC error, `pitch_wheel == 1` exactly, and the voice is clean and repeatable. The random walk may keep running; it is simply not applied.
- **Smoothing:** `update_params` moves `param[CUTOFF]`, `param[RESONANCE]` and `param[ENVMOD]` toward their CC targets with a one-pole filter (tau about 15 ms, at the rate of the 16-sample update). This is against zipper noise during the CC 74 sweep in the pieces.
- **Slide (CC 5):** `slew_coeff` comes from tau = `60 * 2^(val/127)` ms, so 60–120 ms. The default is 64, about 85 ms. Turn on `auto_legato = 1` in init: a new note while the gate is high slides (`slide_to_note`, with no retrigger).
- **CPU, sound unchanged:**
  - Cache `logf(osc_freq)` whenever `osc_freq` changes. Today `at_render` calls `fm_logf` twice a sample.
  - When the voice is idle (amp released and `amp_y < 1e-6`, with the gate down), set `idle = 1` again so the voice stops costing CPU. ATEK never sets it back.
- **Sample rate:** `ac_init(v, 44117.647f)`, the host's real rate. ATEK passes 44100, which would put the pitch 0.7 cents sharp.

## The spec, point by point
- **`polyphony = 1`:** one voice, last-note priority.
  - The note stack holds 16 entries. When it is full, the oldest is dropped.
  - When the current note is released and older notes are still held, the voice slides back to the most recent of them.
  - When the stack is empty, the gate goes down (`ac_gate(v,0,…,0,0)`).
  - (checked by: the `steal` and `chord8` phases of `check_module.py`)
- **CC64 / CC123:**
  - While the pedal is down, note offs mark notes as sustained. Pedal up releases them.
  - CC 123 and CC 120 clear the stack and drop the gate. The behaviour script ends `chord8` with CC 123 and no note offs.
  - (checked by: the `sustain_release` and `all_off` phases and the warnings in `report.json`)
- **Threading:** `note`, `cc` and `midi` run in the main loop. They only push `{kind, a, b}` into a 64-entry single-writer ring (`volatile` head/tail, one writer each, as RULES.md asks). `render()` drains the ring, then runs the note stack, `ac_gate` and `ac_set`. The voice is touched only in the interrupt.
- **`[budgets] ram_kib = 16`:**
  - Estimated about 4 KiB: the voice struct (about 110 floats plus 8 biquads, under 1 KiB), the mono float block (256 × 4 = 1 KiB), the ring (about 256 B), the note stack, the settings and the wrapper.
  - (checked by: the RAM line of `report.json`)
- **`[budgets] flash_kib = 64`:**
  - Estimated 15–25 KiB: the voice at -O2 with fastmath inlined (about 10–15 KiB) and a wrapper using the host's text only (no fonts or images, about 4 KiB).
  - (checked by: the `.dock` size in `report.json`)
- **`[budgets] cpu_worst_pct = 35`:** this is the main risk; see *Risks*.
  - Estimated from the work per output sample:
    - 4 × (osc + 1-pole + ladder with 5 `tanh` + 6 biquads), which is about 20 `tanh` and 24 biquads;
    - plus one `filt_coeffs` (one division), `exp2f`, `expf`, the amp envelope and the declick;
    - plus 3 post-filters and 2 `tanh`.
  - (checked by: the worst block in `build/check/acid1/emu/log.txt` and the CPU line of `report.json`)
- **`[[accept]]` pitch, note 57 → 220 Hz ±5 cents, with CC 74/71/75 at 127/0/0 and CC 77 at 0:**
  - CC 3 is not sent, so its default must be 64 (0 semitones).
  - CC 70 is not sent, so the default must be saw.
  - Extras at 0 remove drift and DAC error.
  - A4 = 440 and sr = 44117.647, so `pitch_to_freq(57)` = 220.000 Hz. `fm_expf` and `fm_logf` errors are about 1e-3 cents.
  - Even with env mod at 0, Open303's measured mapping keeps `env_scaler` at about 0.74, so the cutoff still moves somewhat. With the cutoff open, the saw's fundamental still dominates.
  - (checked by: `[[accept]]` pitch in `report.json`)
- **`[[accept]]` level, note 45, velocity 127, default panel, peak −6 dBFS ±4 dB:**
  - Velocity 127 is accented.
  - The wrapper converts with one constant gain: `q = s * G`, where `G` is set from a measured peak so that this note peaks at −6 dBFS. Then a NaN guard, then add to L and R, then clamp to ±32767.
  - Set `G` once, in step 2. After that only measure it again; never tune `G` per check.
  - (checked by: `[[accept]]` level in `report.json`)
- **Target: accent threshold, velocity ≥ 100:**
  - `accent = vel >= 100`, in one place in the wrapper.
  - The behaviour script plays at velocity 100, so its notes are accented. That is fine.
  - (checked by: `sim/accent.txt`, notes at 99 and 100)
- **Target: accented louder by ≥ 3 dB and brighter:**
  - Open303 adds `(0.45 + 4*accent_gain)*main_out` to the amp and `accent_gain*rc2` to the cutoff.
  - At the default accent (CC 76 = 64, which is 0.5) this is estimated at about +7 dB before the OTA and the saturation squash it.
  - (checked by: `sim/accent.txt`, note 45 at velocity 90 vs 127; measure the peak dB and the spectral centroid of the first 100 ms from `build/hbsim/.../sim.wav` with a throwaway script under `build/`)
- **Target: decay 200–2000 ms (±20 %), accented fixed at 200 ms:**
  - Taken as the time constant of the filter envelope (to 1/e), as Open303's `normalDecay` and `accentDecay` are.
  - (checked by: `sim/decay.txt`. Use CC 72 at 0 and at 127, at velocity 90 and at 127, with resonance 0, cutoff low and env mod 127. Fit the decay of the cutoff, or log `main_y` from a host-only debug build under `build/`.)
  - The PR says which definition was used.
- **Target: slide, within 10 cents in about 3 tau, tau 60–120 ms ±30 %:**
  - CC 5 gives tau 60–120 ms.
  - Legato (a note on while one is held) slides without retriggering the envelopes.
  - (checked by: `sim/slide.txt`, A1 then A2 overlapped, at CC 5 = 0, 64 and 127. Track the pitch through the glide from `sim.wav` and confirm that the amplitude shows no new attack.)
- **Target: resonance at max gives a clear peak and no self-oscillation that holds after note off:**
  - The output is multiplied by the amp envelope, which releases in 1 ms (50 ms when accented) after the gate drops.
  - The ladder's runaway guard stays.
  - (checked by: `sim/reso.txt`, CC 71 = 127 with a held note, then note off. It must be quiet 4 s later, as the behaviour check requires.)
- **Target: tuning range ±12 semitones (±1):**
  - CC 3 = 0 gives −12 and CC 3 = 127 gives +12.
  - (checked by: `sim/tune.txt`, note 57 with extras off at CC 3 = 0, 64 and 127. Expect 110, 220 and 440 Hz from `sim.wav`.)
- **`[design]` engine:** algorithmic only. No samples and no factory presets: atek303's `factory_presets.h` is not taken.
- **`[design]` extras:** on by default (CC 77 = 64, ATEK's circuit model), scaled by CC 77, with 0 fully clean.
  - (checked by: `sim/extras.txt`. Two renders at CC 77 = 0 must be bit-identical; at 64 the pitch wanders by a few cents.)
- **`[controls]`:** these CCs: 3, 5, 70, 71, 72, 74, 75, 76, 77. Each `val/127` goes to its parameter through the ring. Defaults:

  | CC | Control | Default |
  | --- | --- | --- |
  | 3 | tuning | 64 |
  | 5 | slide | 64 |
  | 70 | waveform | 0 (saw) |
  | 71 | resonance | 64 |
  | 72 | decay | 51 |
  | 74 | cutoff | 44 (ATEK's 0.35) |
  | 75 | env mod | 64 |
  | 76 | accent | 64 |
  | 77 | extras | 64 |

  The same values appear on the panel:
  - KNOB1–4: CUTOFF, RESO, ENV MOD, DECAY;
  - SELECT encoder: ACCENT;
  - ALGORITHM encoder: TUNING;
  - PRESETS encoder: SLIDE;
  - FX button: SAW/SQUARE;
  - EDIT + PRESETS: EXTRAS (or another free encoder).

  The screen is drawn below `HB_TOP` with `H->text` / `H->fill`, without `HB_F_SCREEN` (or with it, as eminent does), and only what changed is redrawn.
- **`[[pieces]]`:** `sim/piece1.txt` (the 16-note line with CC 74 swept from 20 to 110) and `sim/piece2.txt` (A1, saw then square, resonance and env mod at max, decay at min then max). They are for a person to listen to; their `sim.wav` files are named in the PR.

## Steps
1. **First sound.** Port `atek_voice.{c,h}` changing only the sample rate, the saw default and `auto_legato = 1`. Copy `fastmath.h` and `LICENSE-open303.txt`. Write `module.cfg` and a minimal wrapper: the ring, the note stack, CC64/CC123, vel ≥ 100 → accent, and conversion with a temporary `G` of 16384.
   - Then run `hbsim.py modules/acid1 --out build/hbsim` (behaviour): it sounds, it stops, no ASan or UBSan errors.
2. **First full check.** Run `check_module.py modules/acid1 --out build/check`.
   - **Record the worst CPU block in fm1-emu before changing anything.** This is the baseline for the CPU risk.
   - Measure the level `[[accept]]`'s peak and set `G` once.
3. **Strip and extras.** Remove the layer and the options, and add `extras` (CC 77) with the `ota`/`sat`/drift scaling.
   - Then run `hbsim.py` with `sim/extras.txt` and `check_module.py`. The pitch `[[accept]]` must pass.
4. **Tuning, decay, accent, slide.** Change the tuning to ±12 semitones, the decay ranges to Open303's, add the CC 5 slide time, and add the event-side legato and slide-back.
   - Then run `sim/tune.txt`, `sim/decay.txt`, `sim/accent.txt` and `sim/slide.txt`, and measure each target.
5. **Smoothing and waveform ramp.** Add both.
   - Then run `sim/piece1.txt` and `sim/piece2.txt` and listen for zipper noise and clicks.
6. **CPU.** Cache the log, and let the voice go idle when released.
   - Then run `check_module.py`, compare the worst block with step 2's, and check that `sim.wav` is unchanged in step 5's scripts.
   - If the worst block is still over about 30 %, apply the levers under *Risks* in order, with the check after each.
7. **Panel, screen and settings.** Add the panel and the screen. Saving is optional: if added, use a magic-versioned record of the CC values, saved when silent, as eminent does.
   - Then run `check_module.py` (the panel key in fm1-emu must sound).
8. **Final.** Run `check_module.py` and render every `sim/*.txt`.
   - Open a draft PR on `agent/acid1`. Mark every claim measured (with its command), estimated or hardware-unverified.
   - The PR records which decay definition was used and the fastmath MPL-2.0 note.

## Risks
- **CPU is the main risk.** atek303's own wrapper says, as measured on a real FM-1, that its voice takes "about 69 %" of a block with one note held (`atek303_module.c`, line 15). At CLAUDE.md's ratio of 1.5–2x, that is about 35–46 % in fm1-emu, which is at or above the 35 % budget. Measure in step 2 first. Levers that keep the sound, in order:
  1. Cache the log and let the voice idle (step 6).
  2. Move `filt_coeffs` (a polynomial and a division) out of the per-sample path. Compute it every 2 samples with linear interpolation of `f_b0`/`f_k`/`f_gcomp`, and confirm by A/B render that the result is inaudible.
  3. Put `ac_render` and its inlined helpers in `.ram_text` (at most 16 KiB; call it through `HB_FAR`), in case flash fetches are a cost fm1-emu counts.
  4. Use a cheaper `diode()` tanh. The ladder makes 20 calls a sample, and each one above |x| = 0.5 costs an `exp2f` and a division. A rational approximation or a 2 KiB interpolated table could replace it. This changes the sound slightly, which the spec allows as improving the voice, but it must be A/B rendered and named in the PR.

  Dropping the 4x oversampling or the anti-alias filter is not a lever: see *Stop if*.
- **The decay target's definition.** "200–2000 ms" is read as Open303's time constant. If the maintainer meant ATEK's T (to −20 dB), the range differs by a factor of 2.3. State it in the PR. Nothing in `check_module.py` measures this target.
- **The level after saturation.** With the OTA and output saturation on by default, the accented peak is partly limited by `sat`. `G` must be set with the default extras. CC 77 changes the level somewhat (estimated a few dB). The `[[accept]]` only covers the default.
- **The pitch measurement.** The saw is AC-coupled (15 Hz droop) and passes through a 44 Hz high-pass. Neither moves a 220 Hz fundamental. The check's warning about a fundamental 13 dB under its second harmonic does not apply to an open saw.
- **Panel velocity.** fm1-emu plays a panel key through `note()` (`$FM1_DOCK/firmware/src/dock.c:3385`) at whatever velocity the host gives it. If that velocity is ≥ 100, every panel note is accented. That is harmless to the checks, but say so in the PR.
- **The idle reset.** `trigger_note` resets the oscillator and filter state only when idle. With idle now set again after release, a note after silence starts from zero state, as Open303 does. Confirm there is no click at onset in `sim/piece1.txt`.

## Stop if
- The worst block in fm1-emu stays over 35 % after the levers under *Risks* that keep the voice's character. Meeting it would mean removing the 4x oversampling, the anti-alias filter or the diode ladder. That is a change to the spec's design: report the measured figures and stop.
- Any check could pass only by changing a tolerance, a budget, `config/`, `tools/`, `sdk/` or `tests/`, or by editing `spec.toml` or `PLAN.md`.
- The level `[[accept]]` (−6 dBFS ±4) cannot be met with one fixed `G` and the default panel, without clipping elsewhere in the behaviour run (a sample beyond 4x full scale).
- The fm1-dock commit's copies of `atek_voice.c` or `fastmath.h` carry a licence other than the ones above (GPL-3.0-or-later with MIT Open303 parts, and MPL-2.0 without an "Incompatible With Secondary Licenses" notice).
- A target turns out to contradict another, or Open303's behaviour, in a way that needs the maintainer's ruling. For example, if a 200 ms accent decay cannot coexist with ATEK's accent accumulation.
