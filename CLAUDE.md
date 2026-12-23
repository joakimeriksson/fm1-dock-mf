# fm1-dock-mf: the module factory — notes for agents

This repository is where modules for **fm1-dock** (the host firmware for the M-VAVE FM-1 and the SMK-37 that loads
synth modules from flash) are built, and where existing synths are ported to it. Each module is a directory under
`modules/` that builds, with fm1-dock's tools, into a `.dock` file. fm1-dock itself is another repository: it stays
the host and uses what is built here. Modules are asked for here (issues labelled `module-request`), built here
and reviewed here; the factory takes no work from fm1-dock and writes nothing to it. This file says what a module must be, the one command that
says whether it is ready, and what an agent never does.

## Where things are

| Here (fm1-dock-mf) | fm1-dock (`$FM1_DOCK`, a checkout of it: read it, never change it from here) |
| --- | --- |
| `modules/<dir>/`: the modules built and ported here | `firmware/dock/hb_module.h`: the module contract |
| `tools/check_module.py`, `tools/hbsim.py`: the checks | `docs/RULES.md`: the chip's rules |
| `sdk/host/hb_host_sim.c`, `sdk/scripts/`: the harness | `tools/hbmod.py`, `tools/build.py`, `tools/dock.py`: the build and fm1-emu |
| `config/`: per-module sessions, CPU baselines | `modules/`: fm1-dock's own modules, the patterns to copy |
| `agents/`, `tools/factory.py`: the agents | `modules/lib/`: what every module links |
| `tests/broken/`: the factory's own test | |

## The one command

```sh
tools/check_module.py NAME              # modules/NAME here: build, sizes, harness, fm1-emu
tools/check_module.py --changed origin/main
tools/check_module.py --dock NAME       # one of fm1-dock's own modules
```

Run it before every push. It writes `build/check/NAME/report.json`, `build/check/NAME/sim/` (the harness: `sim.wav`,
`sim.json`, `sanitizer.txt`) and, for a synth, `build/check/NAME/emu/` (`audio.wav`, `log.txt` with the host's CPU
figures, the screen at the end). Exit 0 is "ready for a person to listen to", nothing more. CI runs the same command
on every pull request that touches a module.

Needs: `FM1_DOCK` (default `~/work/fm1-dock`), `JIELI_TOOLCHAIN` (default `~/.jieli/toolchain`, from fm1-dock's
`tools/get_toolchain.sh`; on macOS the build runs it in Docker), `FM1_LIVE` (default
`~/work/fm1-emu/target/release/fm1-live`), and gcc with ASan (Linux) or Docker (`gcc:14`) for the harness.

What it checks:

1. **Builds and fits.** fm1-dock's `tools/hbmod.py` builds the `.dock` and fails on RAM, `.ram_text`, relocation and
   ROM-address errors; the file must be under 272 KiB.
2. **Runs safely, on this computer.** `sdk/host/hb_host_sim.c` runs the synth's own sources under ASan and UBSan on
   `sdk/scripts/behaviour.txt`. It fails on a memory error, a NaN reaching an int, other undefined behaviour that
   changes the sound, a sample beyond 4x full scale, or `render()` writing past its 256 frames.
3. **Behaves.** On the same run: a note sounds and stops after its note off; a note held by CC64 stops when the pedal
   comes up; an eight-note chord sounds; sixteen notes steal voices and all stop. "Stops" is quiet (-60 dBFS, DC
   removed) 4 s later, or a tail still falling 3 dB/s; a level that holds is a stuck note. Ignoring CC64 or CC123
   (the host leaves both to the module), shifts and signed overflow in fixed point, headroom before MASTER and a DC
   offset are warnings: reported, not failed.
4. **Runs in fm1-emu.** A synth is packed alone into fm1-dock's host (no SDK), booted in fm1-live, picked, played
   with a panel key, a MIDI note and a MIDI chord. Each must sound; the host must load it, strike nothing and see no
   late block; the worst block must stay under **50 % in fm1-emu**.

5. **Meets its spec.** A module with `spec.toml` must stay within its `[budgets]` (RAM, the `.dock`'s size, the worst
   block in fm1-emu) and meet each `[[accept]]`: `kind = "pitch"` (a held note's fundamental, in cents of `hz`; a
   note 2-8 times too high is caught and named, but a fundamental some 13 dB under its second harmonic reads as an
   octave up), `kind = "level"` (a held note's peak, in dB of `peak_dbfs`) or `kind = "measure"`: a harness script
   written in the spec itself (so nobody but the approver sets the test), and one number the check measures in one
   of its phases: `peak_dbfs`, `rms_dbfs`, `onset_count`, `onset_interval_ms`, `onset_jitter_ms` (steps, an
   arpeggio, a rhythm), `quiet_after_ms`, `led_state`, `leds_lit`, `led_after_ms` (the panel), against `want` ±`tol`,
   or `min` / `max`. Each `[[accept]]` is measured in a harness run of its own, from a fresh init: the module's
   defaults, then only that criterion's `cc` (or its script). Times in the sound are the module's own (its frames at
   44 117.6 Hz, as on the FM-1); times in the LED log are the harness's, which calls `draw()` every 4 blocks. An
   onset is good to about one period of its note (a C2's is 15 ms): the mean spacing of N steps to a period / (N - 1),
   the jitter to a period, so time steps on a high note or a click where the jitter matters. A spec with
   `[[milestones]]` (built in order under one approval, `tools/milestones.py`) is held to the criteria due by the
   milestone `spec.toml`'s header names (`# milestone: 2 of 4, kit`), every one when it names none. A spec's
   `[session]` names the notes levels 3 and 4 play for a module whose notes are not a keyboard's (a drum machine:
   `note`, `chord`, the panel `key`); every check and threshold stays, and `config/sessions.json` is for fm1-dock's
   own modules only.

6. **Has its card.** `catalog.json` beside the module: its card on fm1-dock's module page (`docs/catalog.md`), with
   lengths like the page's other cards. A factory module without one gets a warning: it cannot ship to fm1-dock.

Effects, BLUETOOTH, BIG SCREEN, stages and packs are built and sized only for now. Every `report.json` records what
was checked with what: the module's, the factory's and fm1-dock's commits, fm1-live's hash, the toolchain, the
harness image, and a SHA-256 of every file the check made.

`tools/hbsim.py modules/NAME [SCRIPT]` runs levels 2-3 alone, in seconds. `tools/measure.py OUT level|f0|peaks|onsets|decay`
measures its render (a spec's `[[targets]]` that the check does not: name the command with the figure). Write your own script in its format
(`sdk/host/hb_host_sim.c` lists the commands) to test a feature while you work; keep its output under `build/`.
`tests/broken/` holds ten modules broken on purpose, one bug each: three the harness catches (`nan`, `overflow`,
`stuck`) and seven against a spec (`octave`, `quiet`, `carry`, `fat`, `bloat`, `slow`, `drift`), plus `control`, the same synth
without a bug. `tests/broken/expect.py` checks that each still fails for its own reason and the control passes
(`slow` and `control` need fm1-emu); `tests/check/` tests the check's measurements on synthetic tones. Never "fix"
them.

## A module

- **Interface:** `hb_module_t` in `$FM1_DOCK/firmware/dock/hb_module.h` (HB_ABI 2): `init`, `release`, `note`, `cc`,
  `render`, `ui`, `draw`, `params`, `flags`, `midi` (0: `note` / `cc` only) and `data` (with `HB_F_DATA`). The host
  gives `hb_host_t`, a table of functions; check `HB_HOST_HAS()` before a call newer than ABI 2. A module links
  against nothing of the host's.
- **Audio:** `render(int32_t *out, n)` runs in the audio interrupt and **adds** 256 stereo Q15 frames into a zeroed
  buffer at 24 MHz / 544 = 44 117.6 Hz. It calls nothing of the host's, allocates nothing, never waits.
- **Budgets:** one block is 139 296 ticks (5.8 ms); 64 late blocks in a row and the host stops the module as
  TOO SLOW. 272 KiB module RAM, 16 KiB `.ram_text`, 272 KiB a deploy file. The real FM-1 costs 1.5-2x what fm1-emu
  counts, and that ratio is not measured yet: hence the 50 % gate.
- **The chip's rules:** `$FM1_DOCK/docs/RULES.md`. No `double`; no 64-bit division; `float` only with
  `-mcpu=r3 -mfprev1 -ffp-contract=off` in the module's `cflags`; hardware registers never; per-frame work only where
  it has to be per frame.
- **The panel:** a module that takes the panel (`HB_F_PANEL`) follows `docs/panel.md`: every button that does
  something on the page glows, a state that is on is lit, the keys' LEDs show what plays (16 steps on the lower,
  "white", row: F3 G3 A3 B3 C4 D4 E4 F4 G4 A4 B4 C5 D5 E5 F5 G5), LEDs only from the main loop, all off at `release()`.
  The player cannot read the buttons' printed names: the LEDs are how they learn what to press.
- **The pattern to copy:** `$FM1_DOCK/modules/eminent`: the engine (plain C, no host calls) apart from the wrapper
  (`hb_module_t`, the panel, the screen). `$FM1_DOCK/modules/sine` is the smallest module that works.
- **`module.cfg`:** `name`, `version`, `cflags`, `sources`, `includes` (relative to the module's directory: use these,
  not `-I` paths in `cflags`, which are fm1-dock's), `kind`; fm1-dock's `tools/hbmod.py` docstring has every key.
- **`spec.toml`:** the spec the maintainer approved, beside the module, with its SHA-256 in its header. The
  dispatcher writes it; nobody edits it in a module's pull request (a new spec is approved again on its request).
- **`catalog.json`:** its card on fm1-dock's module page, by `docs/catalog.md`: a description of 140-200
  characters, longer text in `more`, a save text like the other cards'. The builder writes it; the reviewer reads it.
- **`PLAN.md`:** a factory module's plan, by the planner agent from the approved spec, beside it. The dispatcher
  writes it too, and nobody edits it; where a module departs from its plan, its pull request says why.
- **Licence:** every source file starts with `SPDX-License-Identifier: GPL-3.0-only`, or the licence of the code it
  ports if that one allows it (say so in the file, with the source and its commit).

## Never

- Never widen a tolerance, a budget or a gate to make a check pass, and never add a module to `config/` to get a
  failing module through. Fix the module, or say in the pull request that it fails and why.
- Never put a manufacturer's ROM, factory bank, sample set or anything dumped from one into the tree, and no data that
  looks like one. Write the algorithm; take the numbers from published measurements, and cite them.
- Never change fm1-dock from here, deploy to a real FM-1, tag a release or publish to fm1-dock's catalog.
- Never commit `build/` or a `.dock`.
- Never push to `main`. Work on a branch (`agent/<module>` for an agent's own work) and open a draft pull request.

## Claims

Say which kind each claim in a pull request or a commit message is: **measured** (by a command anyone can run again;
name it), **estimated** (and from what), or **hardware-unverified**. A module that passes every check here has still
never played on an FM-1: it is untested until a person has played it on one. The maintainer's verdicts are commit
statuses on the exact commit they judged (`tools/factory.py accept N --listened | --hardware`): `factory/listened`
and `factory/hardware`, apart from the automated `check`.

The agents and their dispatcher: `agents/README.md`.
