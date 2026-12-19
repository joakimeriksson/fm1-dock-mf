# Plan: KITBOX (milestone 1 of 5: voices)

## Approach
KITBOX is built the way robodrums is: an integer engine in plain C (`kb_engine.c/.h`, no host calls) and a wrapper (`kb_module.c`: `hb_module_t`, MIDI, the black keys' LEDs, a small screen). This milestone takes robodrums' structures: strike requests passed from the main loop to `render()` through counters, the `expo()` ranges, the noise source, the SVF and the output stage. The voices themselves are written new from the cited papers: kick 808 and 909, snare 808/909, clap 808/909, and one shared hat voice (closed and open, with the choke) fed by the six-square metal bank. The engine's data is laid out now for all 11 instruments in the CC 16 order, so milestones 2-5 only add DSP, kits and the sequencer and never re-shape it. The sequencer, the patterns and the kits are not built in this milestone.

## Files
- `modules/kitbox/module.cfg`: `name = KITBOX`, `version = 1`, `kind = module`, `cflags = -O2 -std=c11` (no float, so no `-mfprev1`). No `includes`: `$FM1_DOCK/tools/hbmod.py` already adds `-Imodules/lib`, which gives `kk_dsp.h` and `kk_ui.h`. The directory's own `*.c` are built without being named.
- `modules/kitbox/kb_engine.h`: new, `/* SPDX-License-Identifier: GPL-3.0-only */`. Layout adapted from `$FM1_DOCK/modules/robodrums/rd_engine.h` (GPL-3.0-only, fm1-dock; say so in the header).
  - Instrument order, the CC 16 order, used everywhere: `KB_KICK, KB_RIM, KB_SNARE, KB_CLAP, KB_LT, KB_MT, KB_HT, KB_CH, KB_OH, KB_CYM, KB_COW` (`KB_INSTR 11`).
  - Voice slots: one per instrument, except CH and OH, which share `KB_SLOT_HAT` (10 slots, 11 instruments: the spec's "open and closed hat share one").
  - `kb_vpar_t { uint8_t tune, decay, tone, level, mode; }`, with `mode` 0 = 808 and 1 = 909, and `kb_kit_t { kb_vpar_t v[11]; uint8_t volume; char name[12]; }`. Keep both as they are for milestone 2's kits.
  - `kb_voice_t`: phase/inc/bend for resonator 1 and resonator 2 (the snare's second; later the toms), amp and its decay, noise amp and decay, `kk_svf_t` and its coefficients, a one-pole low-pass state, click, burst counter, `active`.
  - `kb_t`: the kit, `vo[10]`, the metal bank `uint32_t mph[6], minc[6]`, the volatile `trig_req[11] / trig_vel[11]` and `trig_done`, a volatile `stop_req / stop_done` for CC 123, `seed`, `ch_vol`.
  - API: `kb_init`, `kb_hit(d, instr, vel)`, `kb_stop_all(d)`, `kb_render(d, out, n)`, `kb_sounding(d)` (a bit per instrument, for the LEDs).
- `modules/kitbox/kb_engine.c`: new, the same header and attribution. Adapted from `rd_engine.c`: `expo()`, the request handling at the top of `rd_render` (lines 124-125), the `kk_noise` / `kk_svf_run` use and the stereo gain/`kk_out` stage (lines 132-188). New code: a `strike_*()` per voice kind and a per-slot render (below). Cite Werner/Abel/Smith DAFx-14, Werner et al. ICMC 2014 and Reid, Synth Secrets 35-37 and 41-43, in comments beside the constants they give.
- `modules/kitbox/kb_module.c`: new, the same header; wrapper pattern from `rd_module.c` and `$FM1_DOCK/modules/eminent`. It holds:
  - `init`, `release`, `note`, `cc`, `midi`, `render`, `ui`, `draw`.
  - The GM map and the black-key table.
  - The LEDs and the screen.
  - Flags `HB_F_SCREEN | HB_F_PANEL`. `HB_F_MIDI_RT` waits for milestone 4.
  - No `H->save` yet: saving is milestone 5.
- `modules/kitbox/catalog.json`: the card, by `docs/catalog.md` (below).
- `modules/kitbox/sim/kit.txt`: the spec's piece, milestone-1 voices only for now. More pieces come with later milestones.
- `spec.toml` and `PLAN.md`: written by the dispatcher, not by the builder.

## The spec, point by point
- **`[budgets]` cpu_worst_pct 25.** Five voices this milestone. Estimated per frame:
  - kick: sine, bend, amplitude, one-pole low-pass, click; 909 adds `kk_tanh`. About 15-20 multiplies.
  - snare: 2 sines and an SVF, about 20.
  - clap: an SVF and the burst counter, about 10.
  - hat: 6 phase adds, 6 sign bits, an SVF, about 15.

  That is about 70 multiplies a frame with all of them struck. Estimated 8-12 % in fm1-emu (544 ticks a frame at 100 %). Checked by: `report.json` emu worst block, with the chord `36 38 39 42`.
- **ram_kib 24.** `kb_t` is about 10 × 80 B + 60 B kit + 50 B = about 1 KiB, plus the wrapper's few hundred bytes. Estimated under 2 KiB now; milestone 4's 16 patterns of about 120 B still fit. Checked by: report RAM.
- **flash_kib 64.** Code only, no tables beyond `kk_dsp`'s. Estimated 10-16 KiB. Checked by: report `.dock` size.
- **polyphony 11.** One slot per instrument; striking a slot again restarts it. CH and OH share a slot, which is the choke. Checked by: the `steal` phase, all quiet 4 s after.
- **`[session]` note 36, chord 36 38 39 42, key 1.**
  - The kick sounds for note 36 at velocity 100.
  - Black key 1 strikes the kick. The velocity is `arg` when it is above 0, else 99 (not an accent).
  - The chord's four are all built in this milestone.
  - Checked by: the harness phases `note`, `chord8` and emu "key / note / chord sound".
- **Accept "kick level, velocity 127", −12…−3.** Aim for about −8 dBFS (see Risks: accent headroom). Checked by: report accept, `peak_dbfs` phase `hit`.
- **Accept snare −14…−3.** Aim for about −9.
- **Accept clap −16…−3.** Aim for about −10.
- **Accept closed hat −20…−6.** Aim for about −13.
- **Accept choke, `quiet_after_ms` ≤ 300.** The CH strike re-inits `KB_SLOT_HAT` with CH coefficients, so the OH's amplitude is replaced and not summed. The CH's default decay must reach −60 dBFS within about 150 ms. robodrums' `kk_k_of_ms(ms/3)` is "to −26 dB in ms", so −60 dB takes about 2.3× that: set the CH default to about 60 ms to −26 dB. Clamp CH `d_hi` so that even full DECAY stays under 250 ms to −60 dB.
- **Accept open hat alone, `quiet_after_ms` ≥ 400.** The OH default is about 350 ms to −26 dB, about 800 ms to −60 dB.
- **Target 808 kick 50-60 Hz after 20 ms, decay up to about 1.5 s.**
  - Default tune 50 → 55 Hz (range 40-80 Hz).
  - Bend: +3 semitones, falling with a 4 ms time constant, so it is within 1 Hz after 20 ms. Werner/Abel/Smith: the bridged-T's frequency settles in the first few ms.
  - DECAY 100 → 1500 ms to −60 dB.
  - Checked by: a one-off `build/kb/f0.py` reading `build/hbsim/sim.wav` (zero crossings 20-200 ms), measured and quoted in the PR.
- **Target snare resonators about 238 / 476 Hz, ±10 %.** 808 mode: two sines at the default tune, at f and 2f, the second about 6 dB down with a shorter decay. Checked by an FFT of the first 50 ms in the same script.
- **Target clap: 4 strikes about 10 ms apart, then a 100-200 ms tail.** Strikes every 441 samples, each with a 3-4 ms decay. On the 4th strike the decay switches to the tail: 150 ms at default DECAY, range 100-200 ms. The band-pass is about 1 kHz (808) or 1.2 kHz (909), with damping about 0.7. Checked by: the onsets in `sim.wav`, quoted.
- **`[design]` voices.**
  - **Kick 808:** a sine with bend, then a one-pole low-pass set by TONE (2-8 kHz cut-off, which takes the click's edge) and a small click (robodrums' line 100).
  - **Kick 909:**
    - pitch: the bend starts at +24 semitones (4×) and falls exponentially with a time constant of 25-40 ms;
    - click: a 2 ms noise burst plus an impulse, its level set by TONE;
    - drive: `kk_tanh` on the voice at about ×2.
  - **Snare:** resonators plus noise high-passed by the SVF (about 2 kHz HP, 808; 909 brighter, 3-4 kHz). TONE is SNAPPY (the noise level). In 909 mode the resonators sit at about 180 / 330 Hz with a 2-semitone bend.
  - **Hats (metal bank):**
    - 808: the six naive squares at 205.3, 304.4, 369.6, 522.7, 540 and 800 Hz (Werner et al. ICMC 2014), summed into an SVF band-pass and high-pass at 7-10 kHz (TUNE).
    - 909 mode: the same bank with pairs XORed (ring-mod-like) plus 20 % noise, about 1.5 kHz higher, and less damping. Synthesized, no samples.
    - The bank runs only while a metal slot is active. Milestone 2's cymbal and cowbell read the same `mph[]`.
  - **No float.** Checked by: cflags carry no FPU flags.
- **`[design]` mode_808_909.** `kb_vpar_t.mode` is read at strike time. Defaults for this milestone: kick 808, snare 909, clap 808, CH and OH 909 (the spec gives kick, snare and hats; the clap and the others are left to the planner: 808). Checked by: `sim/kit.txt` plays both settings by CC 24.
- **`[design]` midi_map.**
  - Notes 35/36 → kick, 38/40 → snare, 39 → clap, 42/44 → CH, 46 → OH.
  - Note 37 (rim), the toms, cymbal and cowbell are mapped now but strike nothing until milestone 2: keep them in the table, with `kb_hit` returning early for an unbuilt slot.
  - Note off is ignored, on any channel.
  - Velocity is linear: `amp = vel * (Q30/127)`.
- **`[design]` accent.** Milestone 2. Leave a single `vel_gain(vel)` function that milestone 2 extends; see Risks.
- **`[design]` controls, this milestone.**
  - CC 7 sets `ch_vol` (100 = unity, as robodrums).
  - CC 16 selects 0-10.
  - CC 20-23 set tune, decay, tone and level, mapped `v*100/127`.
  - CC 24 sets mode (<64 = 808).
  - CC 64 is ignored.
  - CC 123 does `kb_stop_all`. Through `stop_req`, `render` clears every `active` and the amps.
  - Edits apply at the next strike.
  - CC 25-30 and program change wait for their milestones.
  - Checked by: `build/kb/cc.txt` (below) and the `all_off` phase.
- **`[design]` panel, this milestone: the black keys only.**
  - `HB_EV_KEY_DOWN` with k in `{1 3 5 8 10 13 15 17 20 22 25}` → instruments `{KICK SNARE CLAP CH OH CYM LT MT HT RIM COW}`, stored as the table `BLACK[11]`.
  - The white keys and the buttons do nothing yet.
- **`[design]` sequencer, perform, kits; milestones 2-5 (all later).** Nothing of them is built now.

### The LEDs (milestone 1; `docs/panel.md`)
- **Buttons:** all off, since none does anything in this milestone. SEL and HOME are the host's.
- **Black keys:** the five built voices' keys (1 kick, 3 snare, 5 clap, 8 CH, 10 OH) glow (2), and each is lit (1) while its voice sounds (`kb_sounding()`, read in `draw()`). CH and OH share a slot, so remember which of the two struck it last. The unbuilt voices' keys (13, 15, 17, 20, 22, 25) stay off until milestone 2.
- **White keys:** off.
- Set only from `draw()`, only on change: keep a `shown[41]` and call `led()` when the state differs.
- `release()` turns off every LED the module lit.
- Checked by: `build/kb/leds.txt` (below) → `build/hbsim/sim-leds.txt`. Expect K1/K3/K5/K8/K10 at 2 after init, K1 at 1 after `kd 1` and back to 2 when the kick dies, and no ` audio` or ` bad` lines.

### The screen (HB_F_SCREEN)
`kk_head(H, "KITBOX", ...)` plus `kk_params` with TUNE, DECAY, TONE and LEVEL of the selected voice, its name and "808"/"909". It is redrawn on change only, as in robodrums' `draw`.

### The card (`catalog.json`)
- **Its one point:** "an 808/909-style drum machine whose every voice is synthesized, each switchable between the two machines".
- **`description`:** 140-200 characters. Hold its wording to what is built so far; the step sequencer is named only from milestone 3. The `more` field lists the voices built.
- **`save`:** 60-200 characters. For now, say nothing is saved yet; milestone 5 rewrites it.
- **Other fields:**
  - `voices`: `"11 drum voices (5 in this build)"`;
  - `tags`: `["drums", "vintage"]`;
  - `kind`: `analog`;
  - `accent`: a colour not robodrums' red, e.g. `#ff7a1a`.
- Checked by: report check "card".

## Steps
1. **Skeleton that sounds.** Write `module.cfg`, the engine with the instrument layout, `kb_hit`, `kb_render` with only the 808 kick, and the wrapper mapping notes 35/36 and black key 1 to it. Then run `check_module.py`: build, harness and emu must pass, and the kick accept must read −12…−3.
2. **Snare (808 and 909, SNAPPY) and clap (4 bursts plus tail).** Map them to notes 38/40/39 and keys 3/5. Then run `hbsim.py` with `build/kb/hits.txt`, the snare and clap at velocity 127 then 60, 600 ms apart, and read `sim.json` peaks. Then run `check_module.py`.
3. **Metal bank, then the hat slot with CH/OH and the choke.** Map them to notes 42/44/46 and keys 8/10. Then run `check_module.py`: the CH level, choke and open accepts.
4. **909 kick and the 808/909 switch on every built voice.** Add CC 16, 20-24, 7 and 123. Then run `hbsim.py` with `build/kb/cc.txt`, which for each built voice selects it (CC 16), strikes it, sets CC 24 to 127 and strikes it again, then turns DECAY and TONE to 0 and to 127. Check that the peaks stay under −3 dBFS everywhere and nothing sticks, and that the 909 kick at velocity 127 is −12…−3 (it is milestone 2's accept through program change 1, but the voice is built now).
5. **LEDs and screen.** Run `hbsim.py` with `build/kb/leds.txt`: `kd 1`/`ku 1`, `kd 8`, `kd 10`, then `end`. Read `sim-leds.txt`.
6. **Targets.** Measure the kick's f0 and decay, the snare's resonators and the clap's gaps from `sim.wav` (a one-off script under `build/`), and quote them as *measured*. Write `sim/kit.txt`: every built voice's GM notes at 127 then 60, 600 ms apart, in 808 then in 909 via CC 16/24.
7. **Card, then the full `check_module.py`.** The PR quotes the LED lines, the accept values and the CPU figure, and says "hardware-unverified".

## Risks
- **The accent's headroom (commits milestone 2).** Milestone 2 adds about +5 dB over the velocity-99 level for velocity ≥100. Linear velocity 99 is −2.2 dB under 127, so an accented hit at 127 ends up about +2.8 dB over this milestone's unaccented one. The level targets above (kick about −8, snare −9, clap −10, CH −13) leave room for that inside each accept's max. The snare at velocity 40 then sits about 10 dB under its 127 level, about −19, which meets milestone 2's ≤ −16. Measure the peaks in step 2 and keep at least 3.5 dB under each max.
- **`kk_out`'s tanh** compresses peaks above about −6 dBFS. The kick's measured peak may sit below the linear estimate, so calibrate it by measurement.
- **The choke vs. a click.** Replacing the OH's amplitude can click. The CH's own attack masks it; if `sim.wav` shows a step, ramp the old amplitude down over 32 samples.
- **SVF near 10 kHz.** The Chamberlin SVF becomes unstable near fs/6. Clamp the coefficient as robodrums does (0.9 Q30), keep the hat's TUNE range at or below 10 kHz, and watch UBSan overflow warnings.
- **Naive squares alias.** Up to 800 Hz fundamentals, the aliases land among the hat's own metallic partials. Accept that, and do not add bleps (6 per frame would cost CPU).
- **Commits later milestones to:** the CC 16 instrument order as the engine's index; the shared metal bank (the cymbal and cowbell read it); the per-voice `mode` byte; `kb_kit_t` as the kit (milestone 2's four kits are four constant `kb_kit_t`). TIGHT's kick has to be quiet within 600 ms, so keep the kick's DECAY range starting at about 150 ms to −60 dB.
- **CPU at 11 voices (milestone 2's target, about 20 %).** It is not measured yet. Record this milestone's worst block in the PR so milestone 2 can estimate from it.

## Stop if
- A voice can meet its level accept only by changing a tolerance or the session. Report the measured peak instead.
- The choke cannot reach ≤ 300 ms without the CH being inaudibly short (under about 30 ms to −26 dB).
- The 808 kick cannot hold 50-60 Hz after 20 ms while also decaying up to 1.5 s, or the build needs float, a 64-bit division, or anything from a Roland ROM or sample.
- `$FM1_DOCK/tools/hbmod.py` does not put `modules/lib` on the include path for a factory module, and the only way round it would be a `-I` to fm1-dock in `cflags` or a change to `tools/` or `sdk/`.
