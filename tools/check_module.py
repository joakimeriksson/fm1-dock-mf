#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Is a module ready? One command for a person, an agent and CI: the module factory's check (fm1-dock-mf).

  tools/check_module.py NAME [NAME ...]        modules/NAME here (the factory's workshop), each: build, sizes, run on
                                               this computer under the sanitizers, boot in fm1-emu, notes sound
  tools/check_module.py --dock NAME ...        fm1-dock's own modules/NAME (fm1-dock's pull requests: its hook)
  tools/check_module.py PATH                   a module directory anywhere (a module in a repository of its own)
  tools/check_module.py --changed REF          the modules a diff against git REF touches (with --dock: in fm1-dock;
                                               all of them when what every module builds on changed), then the same
  tools/check_module.py --list-changed REF     only print those names, one a line
  --no-emu      build, size and the harness only (no fm1-live)
  --markdown F  also append a summary in Markdown to F (CI: $GITHUB_STEP_SUMMARY)
  --out DIR     where reports go (default build/check): DIR/NAME/report.json, DIR/NAME/sim/, DIR/NAME/emu/

FM1_DOCK points at a checkout of fm1-dock (default ~/work/fm1-dock): the module contract (firmware/dock/hb_module.h),
its build (tools/hbmod.py, tools/build.py) and its emulator runner (tools/dock.py) are fm1-dock's, as for any module
kept outside it. A module's .dock lands in $FM1_DOCK/build/modules/. FM1_LIVE points at fm1-live (default
~/work/fm1-emu/target/release/fm1-live); JIELI_TOOLCHAIN at the JieLi toolchain.

Exit 1 if any module fails a check. The checks:

  1. builds and fits   fm1-dock's tools/hbmod.py builds the .dock (it fails the build on RAM, .ram_text, relocation
                       and ROM address errors); the .dock must fit in a deploy file (272 KiB)
  2-3. on this computer sdk/host/hb_host_sim.c runs the synth's own sources under ASan and UBSan on
                       sdk/scripts/behaviour.txt: no memory error, no NaN reaching an int, nothing beyond 4x full scale,
                       nothing written past the block; a note sounds and stops after its note off, a chord sounds,
                       sixteen notes steal voices and all stop, a note held by CC64 stops when it comes up (a tail that
                       still falls 3 dB/s passes). Ignoring CC64 or CC123 (the host leaves both to the module), fixed
                       point shifts and overflow, headroom over full scale and a DC offset are warnings.
  4. in fm1-emu        a synth is packed alone into fm1-dock's XIP image (tools/build.py --no-package --only: no
                       SDK), booted in fm1-live, picked, and played: a key on the panel, a MIDI note into the DIN
                       jack, a three-note MIDI chord. Each must sound; the host must load it and strike nothing; no
                       block may overrun; the worst block must stay under CPU_GATE % of the emulator's budget.
  5. its spec        with modules/NAME/spec.toml: its [budgets] (RAM, .dock size, worst block in fm1-emu) and each
                       [[accept]] (kind pitch: a held note's fundamental within cents of hz; kind level: its peak
                       within db of peak_dbfs; kind measure: the spec's own harness script, and one of MEASURES in one
                       of its phases, against want and tol, or min and max), each in a harness run of its own.
                       config/sessions.json applies to fm1-dock's own modules only; a spec's [session] (note, chord,
                       key) names the notes 3 and 4 play instead of C4, C3-B4 and panel key 12, for a drum machine,
                       and changes no check. report.json records provenance (commits, fm1-live, toolchain, harness)
                       and a SHA-256 of every file the check made.
  6. its card         with modules/NAME/catalog.json: the card fm1-dock's module page shows when the module ships
                       there (docs/catalog.md): its fields, and lengths like the page's other cards'. A factory module
                       without one gets a warning: it cannot ship to fm1-dock.
  Effects, BLUETOOTH, BIG SCREEN, stages and packs are built and sized only for now.

The CPU gate is on the emulator's count. The real FM-1 costs 1.5-2x that (orrery, esq), so CPU_GATE = 50 %
keeps a module under ~100 % on the device at the worse ratio: until that ratio is measured, a module that passes is
still untested on hardware. fm1-dock's modules that were over the gate before the factory are in
config/cpu_baseline.json with their own worst %: for them the check is that they do not get worse.
"""
import argparse
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import tomllib
import wave
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1]
DOCK = Path(os.environ.get("FM1_DOCK", Path.home() / "work" / "fm1-dock")).expanduser().resolve()
if not (DOCK / "tools" / "hbmod.py").exists():
    raise SystemExit(f"check_module: no fm1-dock at {DOCK} (set FM1_DOCK to a checkout of fm1-dock)")
os.environ.setdefault("JIELI_TOOLCHAIN", str(Path.home() / ".jieli" / "toolchain"))     # fm1-dock's build reads it
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("hbsim", FACTORY / "tools" / "hbsim.py")
hbsim = importlib.util.module_from_spec(_spec)      # the factory's, by its path: fm1-dock's tools/ goes first on
_spec.loader.exec_module(hbsim)                     # sys.path once hbmod is in, and must not shadow it
_spec = importlib.util.spec_from_file_location("milestones", FACTORY / "tools" / "milestones.py")
milestones = importlib.util.module_from_spec(_spec)  # (the same: by its path)
_spec.loader.exec_module(milestones)
sys.path.insert(0, str(DOCK / "tools"))
import hbmod  # noqa: E402  (fm1-dock's)

CPU_GATE = 50.0                     # % of a block (BLOCK_TICKS) in fm1-emu, for a new module
BASELINE = FACTORY / "config" / "cpu_baseline.json"         # fm1-dock's modules over the gate before the factory
SESSIONS = FACTORY / "config" / "sessions.json"             # a module's own session (a rhythm machine, a drone, ...)
DEPLOY_MAX = 272 * 1024             # one deploy file (hb_module.h, tools/hbdeploy.py)
NOT_PLAYED = hbmod.HB_F_FX | hbmod.HB_F_BLE | hbmod.HB_F_MIRROR | hbmod.HB_F_PROBE | getattr(hbmod, "HB_F_STAGE", 0)
EVERYTHING = {                      # a change here can break any module of that repository
    "dock": ("firmware/dock/", "modules/lib/", "modules/module.ld", "modules/fx.ld", "tools/hbmod.py", "tools/build.py",
             "tools/dock.py"),
    "factory": ("tools/check_module.py", "tools/hbsim.py", "sdk/", "config/"),
}

# The session (ms; fm1-live's FM1_BENCH_KEYS, tools/dock.py): the picker opens and picks slot 1 (the module; the
# built-in sine is 0), then a panel key, a MIDI note, a MIDI chord. WINDOWS: where each must sound, in the WAV's
# seconds (the WAV starts when the audio does, ~0.2 s after boot, so the windows start late and end early).
PICK = "700:8,750:8^,900:e6:1,1100:8,1150:8^"
PLAY = ("1500:26@100,2300:26^,"                                 # key 12 (F4) on the panel, velocity 100
        "2600:m903c64,3400:m803c00,"                            # C4 into the DIN jack, channel 1
        "3800:m903c64,3810:m904064,3820:m904364,4600:m803c00,4610:m804000,4620:m804300")   # C E G
RUN_MS = 5600
WINDOWS = {"panel key": (1.5, 2.1), "MIDI note": (2.6, 3.2), "MIDI chord": (3.8, 4.4)}
READY_BY = 1300                     # ms: the module started (the host's log) by then, or the session waits for it
SOUNDS = 64                         # peak (of 32767) that counts as sounding


def shifted(keys, ms):
    """an FM1_BENCH_KEYS script, every event ms later"""
    return ",".join(f"{int(t) + ms}:{e}" for t, e in (k.split(":", 1) for k in keys.split(",") if k))


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def root_of(dock):
    return DOCK if dock else FACTORY


def module_dirs(dock=False):
    m = root_of(dock) / "modules"
    return sorted(d.name for d in m.iterdir() if d.is_dir() and d.name != "lib"
                  and ((d / "module.cfg").exists() or any(d.glob("*.c")))) if m.is_dir() else []


def changed(ref, dock=False):
    """the modules a diff against ref touches; all of them if what every module builds on changed"""
    root = root_of(dock)
    base = git(root, "merge-base", ref, "HEAD").strip()
    files = git(root, "diff", "--name-only", base).splitlines() + \
        git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    if any(f.startswith(EVERYTHING["dock" if dock else "factory"]) for f in files):
        return module_dirs(dock)
    every = set(module_dirs(dock))
    return sorted({f.split("/")[1] for f in files if f.startswith("modules/") and f.count("/") >= 2} & every)


MOUNTS = [FACTORY]                  # what fm1-dock's build mounts into its toolchain's Docker (HB_MOUNT; on a Mac)


def run(cmd, log, env=None):
    t = time.monotonic()
    mounts = os.pathsep.join(dict.fromkeys([*filter(None, os.environ.get("HB_MOUNT", "").split(os.pathsep)),
                                            *map(str, MOUNTS)]))
    r = subprocess.run([str(c) for c in cmd], cwd=DOCK, capture_output=True, text=True,
                       env=dict(env or os.environ, HB_MOUNT=mounts))
    log.write_text(r.stdout + r.stderr)
    return r, time.monotonic() - t


def why_failed(r, log):
    """the last line the failed command printed, and where the rest is"""
    lines = (r.stdout + r.stderr).strip().splitlines()
    return f"{lines[-1] if lines else f'exit {r.returncode}'} (see {shown(log)})"


def shown(p):
    p = Path(p)
    return p.relative_to(FACTORY) if p.is_relative_to(FACTORY) else \
        f"$FM1_DOCK/{p.relative_to(DOCK)}" if p.is_relative_to(DOCK) else p


def peak(frames, t0, t1):
    a, b = int(t0 * 44100) * 2, int(t1 * 44100) * 2
    return max((abs(x) for x in frames[a:b]), default=0)


class Report:
    def __init__(self, name, out):
        self.d = {"module": name, "checks": [], "ok": True}
        self.out = out

    def check(self, check, ok, why, warn=False, **data):
        """warn: a failure is reported but does not fail the module (a behaviour the host leaves to it)"""
        self.d["checks"].append({"check": check, "ok": bool(ok), "why": why, **({"warn": True} if warn else {}), **data})
        if not warn:
            self.d["ok"] &= bool(ok)
        print(f"  {'ok  ' if ok else 'warn' if warn else 'FAIL'} {check}: {why}")
        return ok

    def save(self):
        self.d["artifacts"] = artifacts(self.out)
        (self.out / "report.json").write_text(json.dumps(self.d, indent=2) + "\n")


def module_dir(name, dock=False):
    """modules/NAME here (or fm1-dock's, dock), or a directory given as a path (tests/broken/nan)"""
    return Path(name).resolve() if "/" in name else root_of(dock) / "modules" / name


def check_module(name, out_root, emu=True, baseline=None, dock=False):
    mdir = module_dir(name, dock)
    name = mdir.name
    if not (mdir.is_relative_to(FACTORY) or mdir.is_relative_to(DOCK)) and mdir.parent not in MOUNTS:
        MOUNTS.append(mdir.parent)          # a module in a repository of its own (its sources may reach up)
    out = out_root / name
    out.mkdir(parents=True, exist_ok=True)
    rep = Report(name, out)
    print(f"{name}:")
    rep.d["provenance"] = provenance(mdir)
    if not mdir.is_dir():
        rep.check("exists", False, f"no module directory {shown(mdir)}")
        rep.save()
        return rep.d

    # 1. builds and fits
    dockfile = DOCK / "build" / "modules" / f"{name}.dock"
    dockfile.unlink(missing_ok=True)
    r, secs = run([sys.executable, DOCK / "tools" / "hbmod.py", mdir], out / "build.log")
    if not rep.check("build", r.returncode == 0 and dockfile.exists(),
                     f"fm1-dock's tools/hbmod.py in {secs:.0f} s" if r.returncode == 0 else
                     why_failed(r, out / "build.log")):
        rep.save()
        return rep.d
    blob = dockfile.read_bytes()
    h, relocs, _ = hbmod.parse(blob)
    size = {"file": len(blob), "code": h["code_size"], "data": h["data_size"], "bss": h["bss_size"],
            "ram_text": h["rt_size"], "ram": h["data_size"] + h["bss_size"], "relocs": h["n_relocs"]}
    rep.d.update(name=h["name"], version=h["version"], flags=h["flags"], size=size)
    rep.check("fits", len(blob) <= DEPLOY_MAX,
              f"{len(blob) / 1024:.1f} KiB of {DEPLOY_MAX // 1024} KiB a deploy file; RAM {size['ram'] / 1024:.1f} KiB, "
              f".ram_text {size['ram_text']} B (hbmod checked their limits)")

    # config/sessions.json is for fm1-dock's own modules, by name: a module made here (or anywhere else) gets the
    # standard session, whatever it is called, with the notes its approved spec's [session] names, if it names any
    session = json.loads(SESSIONS.read_text()).get(name, {}) if SESSIONS.exists() and \
        mdir.parent == DOCK / "modules" else {}
    spec = read_spec(mdir, rep)
    if not session and spec is not None:
        session = spec_session(spec)
        if session:
            rep.d["session"] = session["why"]
            print(f"  session: {session['why']}")
    # 2 and 3. runs safely and behaves, on this computer (sdk/host/hb_host_sim.c)
    if h["flags"] & NOT_PLAYED:
        rep.d["sim"] = "skipped: not a synth (effects run through fm1-dock's tests/fx_host.c, not yet here)"
    elif hbmod.read_cfg(mdir).get("parts"):
        rep.d["sim"] = "skipped: a pack (its parts are checked as their own modules)"
    else:
        check_sim(mdir, out, rep, session)

    # 2. runs, in fm1-emu
    if h["flags"] & NOT_PLAYED:
        rep.d["emu"] = "skipped: not a synth (effects, BLUETOOTH, BIG SCREEN, stages wait for the Phase 1 host harness)"
        print(f"  skip emu: {rep.d['emu']}")
    elif not emu:
        rep.d["emu"] = "skipped: --no-emu"
    else:
        base = (baseline or {}).get(name) if mdir.parent == DOCK / "modules" else None
        check_emu(mdir, h["name"], out, rep, session, base)
    if spec is not None:
        check_acceptance(mdir, out, rep, spec, session, size)
    if mdir.parent == FACTORY / "modules" or (mdir / "catalog.json").exists():
        check_catalog(mdir, rep, h["name"])
    rep.save()
    return rep.d


# ---- 6. the card on fm1-dock's module page (modules/NAME/catalog.json; docs/catalog.md)

CARD_KEYS = {"title", "module", "by", "author_url", "original", "license", "voices", "description", "more", "save",
             "imports", "songs", "tags", "kind", "accent", "alt", "links"}
CARD_NEEDS = ("title", "module", "by", "license", "voices", "description", "tags", "kind", "accent", "alt")
CARD_KINDS = ("analog", "digital", "keys", "ambient", "effect", "utility", "play")
# lengths in characters, from the page: fm1-dock's 45 cards (docs/modules/modules.json, v1.1.1) have descriptions of
# 117-193 (median 160) and save texts of median 106; the maintainer's rule: a description of 140-200, longer text in
# `more`, save and import texts as long as the other cards', so that no card is much taller than its neighbours
CARD_LEN = {"title": (2, 14), "voices": (1, 90), "description": (140, 200), "more": (30, 600), "save": (60, 200),
            "songs": (20, 350), "alt": (15, 180), "by": (2, 60), "license": (3, 160)}
CARD_FILLED = ("file", "version", "size_kib", "screenshot", "source", "untested", "hub")   # the ship step's


def card_problems(d, name):
    """what is wrong with a module's card d (catalog.json, parsed) for the module the host calls name: [] if nothing"""
    if not isinstance(d, dict):
        return ["catalog.json must be one JSON object"]
    bad = [f"{k}: not a card field" + (" (the ship step writes it)" if k in CARD_FILLED else "") for k in d
           if k not in CARD_KEYS]
    bad += [f"{k}: missing" for k in CARD_NEEDS if not d.get(k)]
    for k, (lo, hi) in CARD_LEN.items():
        v = d.get(k)
        if v is None:
            continue
        if not isinstance(v, str) or "\n" in v:
            bad.append(f"{k}: one line of text")
        elif not lo <= len(v.strip()) <= hi:
            bad.append(f"{k}: {len(v.strip())} characters, the page's cards have {lo}-{hi}" +
                       ("; put the rest in `more`" if k == "description" and len(v) > hi else ""))
    if d.get("module") and d["module"] != name:
        bad.append(f"module: {d['module']!r}, but the module calls itself {name!r} (module.cfg's name)")
    t = d.get("tags")
    if t is not None and (not isinstance(t, list) or not 1 <= len(t) <= 6 or
                          not all(isinstance(x, str) and re.fullmatch(r"[a-z0-9][a-z0-9 -]{0,23}", x) for x in t)):
        bad.append("tags: 1 to 6 lowercase words, as the page's other cards have")
    if d.get("kind") and d["kind"] not in CARD_KINDS:
        bad.append(f"kind: one of {', '.join(CARD_KINDS)}")
    if d.get("accent") and not (isinstance(d["accent"], str) and re.fullmatch(r"#[0-9a-fA-F]{6}", d["accent"])):
        bad.append("accent: a colour as #rrggbb")
    for k in ("author_url", "original"):
        if d.get(k) and not (isinstance(d[k], str) and d[k].startswith("https://")):
            bad.append(f"{k}: an https:// link")
    links = d.get("links")
    if links is not None and (not isinstance(links, list) or not all(
            isinstance(x, dict) and isinstance(x.get("label"), str) and str(x.get("url", "")).startswith("https://")
            for x in links)):
        bad.append("links: a list of {label, url} with https:// links")
    im = d.get("imports")
    if im is not None:
        if not isinstance(im, dict) or not all(isinstance(im.get(k), str) and im[k] for k in
                                               ("label", "accept", "what")):
            bad.append("imports: {label, accept, what[, warn]}")
        elif not 40 <= len(im["what"]) <= 200 or len(im.get("warn") or "") > 200:
            bad.append("imports: `what` of 40-200 characters, `warn` at most 200, like the page's other imports")
    return bad


def check_catalog(mdir, rep, name):
    f = mdir / "catalog.json"
    if not f.exists():
        rep.check("card", False, "no catalog.json: the module cannot ship to fm1-dock (docs/catalog.md)", warn=True)
        return
    try:
        d = json.loads(f.read_text())
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        rep.check("card", False, f"catalog.json does not parse: {e}")
        return
    bad = card_problems(d, name)
    rep.check("card", not bad, "; ".join(bad) if bad else
              f"catalog.json: fm1-dock's card, a description of {len(d['description'].strip())} characters")


# ---- 5. what the approved spec asks for (modules/NAME/spec.toml): [budgets] and [[accept]]

HB_RATE = 24e6 / 544                # the FM-1's sample rate: what a module renders for (the WAV header says 44100)
ACCEPT_KINDS = ("pitch", "level", "measure")
NOTE_KINDS = ("pitch", "level")         # a held note, in a script the check writes
# kind = "measure": the spec's own harness script (in the spec: approved with it, so the module's author cannot weaken
# the test), run from a fresh init, and one of these numbers measured in one of its phases, by the check alone:
MEASURES = {
    "peak_dbfs": "dBFS", "rms_dbfs": "dBFS",                   # the phase's peak, its AC rms
    "onset_count": "onsets", "onset_interval_ms": "ms",        # notes starting in the phase; their mean spacing
    "onset_jitter_ms": "ms",                                    # the worst spacing's distance from that mean
    "quiet_after_ms": "ms",                                     # from the phase's start until it stays quiet
    "led_state": "", "leds_lit": "LEDs",                        # led's state at the phase's end; how many are on then
    "led_after_ms": "ms",                                       # from the phase's start to led's first change to state
}
LED_MEASURES = ("led_state", "led_after_ms")


def read_spec(mdir, rep):
    """modules/NAME/spec.toml, parsed, or None (no spec: nothing more to accept). A spec that does not parse fails"""
    f = mdir / "spec.toml"
    if not f.is_file():
        return None
    try:
        spec = tomllib.loads(f.read_text())
    except tomllib.TOMLDecodeError as e:
        rep.check("spec", False, f"spec.toml does not parse: {e}")
        return None
    bad = [a for a in spec.get("accept", []) if a.get("kind") not in ACCEPT_KINDS]
    if bad:
        rep.check("spec", False, f"[[accept]] kind {bad[0].get('kind')!r} is not one of {', '.join(ACCEPT_KINDS)}")
    for i, a in enumerate(spec.get("accept", [])):
        why = measure_problem(a) if a.get("kind") == "measure" else None
        if why:
            rep.check("spec", False, f"[[accept]] {i + 1} ({a.get('what') or 'measure'}): {why}")
    why = session_problem(spec)
    if why:
        rep.check("spec", False, why)
    try:
        spec["_now"] = milestones.now(spec, f.read_text())
    except ValueError as e:
        rep.check("spec", False, str(e))
        spec["_now"] = None
    rep.d["spec"] = {"file": str(shown(f)), "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
    if spec.get("milestones") and spec["_now"]:
        ms, now = spec["milestones"], spec["_now"]
        later = [a.get("what") or a.get("kind") for a in spec.get("accept", []) if milestones.due_from(spec, a) > now]
        rep.d["milestone"] = {"now": now, "of": len(ms), "name": ms[now - 1]["name"], "later": later}
        print(f"  milestone {now} of {len(ms)} ({ms[now - 1]['name']}): " +
              (f"{len(later)} criteria of later milestones not checked yet" if later else "every criterion is due"))
    return spec


def check_acceptance(mdir, out, rep, spec, session, size):
    """the spec's own criteria: its budgets (RAM, flash, worst block in fm1-emu) and each [[accept]] (a held note's
    pitch or level, in a run of the harness of its own)"""
    b = spec.get("budgets", {})
    if "ram_kib" in b:
        rep.check("accept: RAM budget", size["ram"] <= b["ram_kib"] * 1024,
                  f"{size['ram'] / 1024:.1f} KiB of the spec's {b['ram_kib']} KiB")
    if "flash_kib" in b:
        rep.check("accept: flash budget", size["file"] <= b["flash_kib"] * 1024,
                  f"{size['file'] / 1024:.1f} KiB of the spec's {b['flash_kib']} KiB")
    if "cpu_worst_pct" in b:
        cpu = rep.d.get("cpu")
        if cpu:
            rep.check("accept: CPU budget", cpu["worst_pct"] <= b["cpu_worst_pct"],
                      f"worst block {cpu['worst_pct']:.1f} % in fm1-emu, the spec's budget {b['cpu_worst_pct']} %")
        else:
            rep.check("accept: CPU budget", False, "not measured (no fm1-emu run: --no-emu, or not a synth)",
                      warn=True)
    due = milestones.due(spec, spec.get("_now") or 1)      # a spec with milestones: those due by the one built
    check_measures(mdir, out, rep, [a for a in due if a.get("kind") == "measure" and not measure_problem(a)], session)
    items = [a for a in due if a.get("kind") in NOTE_KINDS]
    if not items:
        return
    # each criterion in a harness run of its own: a fresh init, the module's defaults, then only its own CCs (one
    # run for all would carry one criterion's CCs into the next, and measure a panel the spec did not ask for)
    T0 = 3.0                                            # the note starts here, in each run (s)
    ran = []
    for i, a in enumerate(items):
        lines = [f"# the spec's [[accept]] criterion {i + 1} (tools/check_module.py writes this)", "0 phase lead"]
        lines += [f"{int(T0 * 1000) - 100} cc {int(num)} {int(val)}" for num, val in a.get("cc", [])]
        lines += [f"{int(T0 * 1000)} phase accept", f"{int(T0 * 1000)} on {int(a['note'])} {int(a.get('velocity', 100))}",
                  f"{int(T0 * 1000) + 1500} off {int(a['note'])}", f"{int(T0 * 1000) + 3000} end"]
        d = out / "accept" / str(i + 1)
        d.mkdir(parents=True, exist_ok=True)
        (d / "script.txt").write_text("\n".join(lines) + "\n")
        ran.append(hbsim.run(mdir, d / "script.txt", out=d, packs=session.get("packs", ())))
    bad = [r for r in ran if not (r["ran"] and r["rc"] == 0)]
    if not rep.check("accept: harness runs", not bad, f"the spec's {len(items)} criteria, each from a fresh init"
                     if not bad else f"did not run (see {bad[0]['log']})"):
        return
    for a, r in zip(items, ran):
        w = wave.open(str(r["wav"]))
        raw = w.readframes(w.getnframes())
        left = struct.unpack(f"<{len(raw) // 2}h", raw)[::2]
        what = a.get("what") or f"{a['kind']}, MIDI {a['note']}"
        t0 = T0
        if a["kind"] == "pitch":
            seg = left[int((t0 + 0.6) * HB_RATE):int((t0 + 1.4) * HB_RATE)]
            f, strength, edge, k = pitch(seg, float(a["hz"]))
            cents = 1200 * math.log2(f / a["hz"]) if f else None
            ok = f is not None and k == 1 and not edge and strength >= 0.8 and abs(cents) <= float(a.get("cents", 5))
            rep.check(f"accept: {what}", ok, (f"{f:.2f} Hz, {cents:+.1f} cents from {a['hz']} Hz (±{a.get('cents', 5)}; "
                      f"correlation {strength:.2f})" if f else "no pitch found") +
                      (f"; it plays {multiple_name(k)}" if k > 1 else "") +
                      ("; more than a semitone off" if edge else ""), measured_hz=f, cents=cents, multiple=k)
        else:
            seg = left[int((t0 + 0.1) * HB_RATE):int((t0 + 1.4) * HB_RATE)]
            p = dbfs(max((abs(v) for v in seg), default=0))
            want, tol = float(a["peak_dbfs"]), float(a.get("db", 3))
            rep.check(f"accept: {what}", abs(p - want) <= tol, f"peak {p:.1f} dBFS, the spec's {want:+.1f} ±{tol} dB",
                      peak_dbfs=round(p, 2))


def measure_problem(a):
    """why a kind = "measure" criterion cannot be measured as written, or None"""
    if not isinstance(a.get("script"), str) or not a["script"].strip():
        return "script: the harness script itself, in the spec (sdk/host/hb_host_sim.c lists its commands)"
    if not isinstance(a.get("phase"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,31}", a["phase"]):
        return "phase: the name of one of the script's phases"
    if not re.search(rf"^\s*\d+\s+phase\s+{re.escape(a['phase'])}\s*$", a["script"], re.M):
        return f"its script has no phase {a['phase']}"
    if a.get("measure") not in MEASURES:
        return f"measure: one of {', '.join(MEASURES)}"
    led = a.get("led")
    if a["measure"] in LED_MEASURES and not (isinstance(led, str) and re.fullmatch(r"[A-Z0-9_]{1,12}", led)):
        return "led: the LED's name as the harness writes it (PLAY, K7, X14 ...)"
    def num(k):
        return isinstance(a.get(k), (int, float)) and not isinstance(a.get(k), bool)
    if not ((num("want") and num("tol") and a["tol"] >= 0) or num("min") or num("max")):
        return "want and tol, or min, or max (numbers)"
    if "state" in a and a["state"] not in (0, 1, 2):
        return "state: 0, 1 or 2"
    return None


SESSION_KEYS = {"note", "chord", "key", "why"}
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def note_name(n):
    return f"{NOTE_NAMES[n % 12]}{n // 12 - 1}"


def session_problem(spec):
    """why a spec's [session] cannot be used, or None (also when it has none). A [session] names the notes the
    standard tests play, for a module whose notes are not a keyboard's (a drum machine on the GM map): note (the
    single note, and the one held under CC64; MIDI C4 otherwise), chord (1 to 8 notes; C3 to B4 in the harness,
    C E G in fm1-emu otherwise) and key (the panel key fm1-emu plays, 0 = F3 .. 26 = G5; 12, F4, otherwise). It
    changes which notes are played, never which checks run or what they must find"""
    s = spec.get("session")
    if s is None:
        return None
    if not isinstance(s, dict) or not s or set(s) - SESSION_KEYS:
        return f"[session]: {', '.join(sorted(SESSION_KEYS))} only (it picks the notes the standard tests play)"
    note = lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 127
    if "note" in s and not note(s["note"]):
        return "[session] note: a MIDI note, 0-127"
    if "chord" in s and not (isinstance(s["chord"], list) and 1 <= len(s["chord"]) <= 8
                             and all(note(v) for v in s["chord"]) and len(set(s["chord"])) == len(s["chord"])):
        return "[session] chord: 1 to 8 different MIDI notes"
    if "key" in s and not (isinstance(s["key"], int) and not isinstance(s["key"], bool) and 0 <= s["key"] <= 26):
        return "[session] key: a panel key, 0 (F3) to 26 (G5)"
    if "why" in s and not isinstance(s["why"], str):
        return "[session] why: text"
    if not set(s) & {"note", "chord", "key"}:
        return "[session]: note, chord or key"
    return None


def behaviour_for(s):
    """sdk/scripts/behaviour.txt with a [session]'s notes: the note phase's and the sustain phase's note, and the
    chord8 phase's chord; every phase, time and other line as it is"""
    note, chord, out, phase, struck = s.get("note"), s.get("chord"), [], None, False
    for line in hbsim.SCRIPT.read_text().splitlines():
        f = line.split()
        if len(f) >= 3 and f[1] == "phase":
            phase = f[2]
        elif len(f) >= 3 and f[1] in ("on", "off") and note is not None and phase in ("note", "sustain", "sustained"):
            line = " ".join([f[0], f[1], str(note), *f[3:]])
        elif len(f) >= 3 and f[1] == "on" and chord and phase == "chord8":
            if struck:
                continue
            struck = True
            out += [f"{int(f[0]) + 10 * i} on {v} {f[3] if len(f) > 3 else 100}" for i, v in enumerate(chord)]
            continue
        out.append(line)
    return "# sdk/scripts/behaviour.txt with the spec's [session] notes (tools/check_module.py writes this)\n" + \
        "\n".join(out) + "\n"


def play_for(s):
    """the fm1-emu session (FM1_BENCH_KEYS, as PLAY) with a [session]'s panel key, note and chord"""
    key, note, chord = s.get("key", 12), s.get("note", 60), s.get("chord") or [60, 64, 67]
    return ",".join([f"1500:{14 + key}@100", f"2300:{14 + key}^", f"2600:m90{note:02x}64", f"3400:m80{note:02x}00"]
                    + [f"{3800 + 10 * i}:m90{v:02x}64" for i, v in enumerate(chord)]
                    + [f"{4600 + 10 * i}:m80{v:02x}00" for i, v in enumerate(chord)])


def spec_session(spec):
    """the check's session from a spec's [session], or {} (none, or one that does not fit: read_spec fails it)"""
    s = (spec or {}).get("session")
    if not s or session_problem(spec):
        return {}
    said = ", ".join(x for x in (f"note {s['note']}" if "note" in s else "",
                                 "chord " + " ".join(map(str, s["chord"])) if "chord" in s else "",
                                 f"panel key {s['key']}" if "key" in s else "") if x)
    return {"behaviour": behaviour_for(s), "play": play_for(s), "note": s.get("note", 60), "chord": s.get("chord")
            or list(range(8)),
            "why": f"the spec's [session] ({said})" + (f": {s['why']}" if s.get("why") else "")}


def check_measures(mdir, out, rep, items, session):
    """each kind = "measure" criterion: its script in a harness run from a fresh init (criteria with the same script
    share one), then its number from that run's sound (sim.wav) or LED log (sim-leds.txt), in its phase"""
    runs = {}
    for i, a in enumerate(items):
        what = a.get("what") or f"{a['measure']} in {a['phase']}"
        text = a["script"].strip() + "\n"
        if text not in runs:
            d = out / "accept" / f"m{len(runs) + 1}"
            d.mkdir(parents=True, exist_ok=True)
            (d / "script.txt").write_text('# a [[accept]] kind = "measure" script, from the spec '
                                          f"(tools/check_module.py writes this)\n{text}")
            runs[text] = hbsim.run(mdir, d / "script.txt", out=d, packs=session.get("packs", ()))
        r = runs[text]
        if not (r["ran"] and r["rc"] == 0):
            rep.check(f"accept: {what}", False, f"its script did not run (see {r['log']})")
            continue
        try:
            v, how = measure(a, r)
        except ValueError as e:
            rep.check(f"accept: {what}", False, str(e))
            continue
        unit = MEASURES[a["measure"]]
        if a.get("want") is not None and a.get("tol") is not None:
            ok = v is not None and abs(v - a["want"]) <= a["tol"]
            rule = f"the spec's {float(a['want']):.1f} ±{a['tol']}"
        else:
            lim = {k: a[k] for k in ("min", "max") if a.get(k) is not None}
            ok = v is not None and v >= lim.get("min", -math.inf) and v <= lim.get("max", math.inf)
            rule = "the spec's " + " and ".join(f"{k} {x}" for k, x in lim.items())
        shown_v = "none" if v is None else f"{v:.2f}".rstrip("0").rstrip(".") + (f" {unit}" if unit else "")
        rep.check(f"accept: {what}", ok, f"{a['measure']} {shown_v} in phase {a['phase']}, {rule}" +
                  (f" ({how})" if how else ""), measured=v, measure=a["measure"])


ONSET_HI, ONSET_LO = 10 ** (-12 / 20), 10 ** (-18 / 20)     # of the phase's peak: up through -12 dB from under -18 dB
HOP = 128                                                   # frames
QUIET_WIN = 2048                                            # frames of AC rms for quiet_after_ms


def phase_window(r, name):
    """(start, end) in the harness's ms of the run's first phase named name; ValueError if it has none"""
    ph = next((p for p in (r.get("stats") or {}).get("phases", []) if p["name"] == name), None)
    if not ph:
        raise ValueError(f"the run has no phase {name} (an empty phase is not kept)")
    return ph["start_ms"], ph["end_ms"]


def measure(a, r):
    """(the number, a note on how it was measured) of criterion a in harness run r. Times in the sound are the
    module's (its frames at 24 MHz / 544, as on the FM-1); times in the LED log are the harness's ms"""
    t0, t1 = phase_window(r, a["phase"])
    m = a["measure"]
    if m in ("led_state", "leds_lit", "led_after_ms"):
        return led_measure(a, r["wav"].parent / "sim-leds.txt", t0, t1)
    w = wave.open(str(r["wav"]))
    raw = w.readframes(w.getnframes())
    x = struct.unpack(f"<{len(raw) // 2}h", raw)[::2]
    f0, f1 = int(t0 * 44.1), min(int(t1 * 44.1), len(x))      # the harness counts 44 100 frames a script second
    seg = x[f0:f1]
    if len(seg) < HOP:
        raise ValueError(f"phase {a['phase']} is too short to measure ({len(seg)} frames)")
    if m == "peak_dbfs":
        return dbfs(max(abs(v) for v in seg)), ""
    if m == "rms_dbfs":
        mean = sum(seg) / len(seg)
        return dbfs(math.sqrt(sum((v - mean) ** 2 for v in seg) / len(seg))), ""
    if m == "quiet_after_ms":
        return quiet_after(seg), f"AC rms over {QUIET_WIN} frames under {QUIET_DBFS:.0f} dBFS to the phase's end"
    ons = onsets(seg)
    if m == "onset_count":
        return float(len(ons)), ""
    if len(ons) < 3:
        raise ValueError(f"{len(ons)} onsets in phase {a['phase']}: at least 3 are needed to measure their spacing")
    gaps = [(b - c) * 1000 / HB_RATE for c, b in zip(ons, ons[1:])]
    mean = (ons[-1] - ons[0]) * 1000 / HB_RATE / (len(ons) - 1)
    if m == "onset_interval_ms":
        return mean, f"{len(ons)} onsets, the mean of {len(gaps)} gaps"
    return max(abs(g - mean) for g in gaps), f"{len(ons)} onsets, mean gap {mean:.2f} ms"


def onsets(seg):
    """frames in seg where a note starts: the level (the largest |sample| of two hops) rises through ONSET_HI of the
    phase's peak after it was under ONSET_LO; each at its first sample at or above that. A sample reaches it at a
    crest of the waveform, so an onset is good to about one period of its note (a C2's is 15 ms, an A5's 1.1 ms):
    onset_interval_ms, the mean of N - 1 gaps, to a period / (N - 1); onset_jitter_ms to a period. Time steps with a
    high note or a click where the jitter matters"""
    peak = max((abs(v) for v in seg), default=0) or 1
    hi, lo = peak * ONSET_HI, peak * ONSET_LO
    out, armed = [], True
    for h in range(0, len(seg) - HOP + 1, HOP):
        lvl = max(abs(v) for v in seg[max(0, h - HOP):h + HOP])
        if armed and lvl >= hi:
            i = next((j for j in range(max(0, h - HOP), h + HOP) if abs(seg[j]) >= hi), h)
            if not out or i > out[-1]:
                out.append(i)
            armed = False
        elif not armed and lvl < lo:
            armed = True
    return out


def quiet_after(seg):
    """ms (module time) from the segment's start until its AC rms stays under QUIET_DBFS; None if it never does"""
    last = None
    starts = list(range(0, max(1, len(seg) - QUIET_WIN + 1), HOP)) + [max(0, len(seg) - QUIET_WIN)]   # to the end
    for h in starts:
        w = seg[h:h + QUIET_WIN]
        mean = sum(w) / len(w)
        if dbfs(math.sqrt(sum((v - mean) ** 2 for v in w) / len(w))) > QUIET_DBFS:
            last = h + len(w)
    if last is None:
        return 0.0
    return None if last >= len(seg) else last * 1000 / HB_RATE


def led_measure(a, path, t0, t1):
    """led_state, leds_lit or led_after_ms from the harness's LED log ("MS NAME STATE [audio] [bad]"), up to its line
    "MS release": what release() turns off at the script's end is not the last phase's state"""
    rows = []
    for ln in (path.read_text().splitlines() if path.exists() else []):
        f = ln.split()
        if f[1:] == ["release"]:
            break
        if len(f) >= 3 and f[0].isdigit() and f[2].isdigit():
            rows.append((int(f[0]), f[1], int(f[2])))
    at_end = {}
    for ms, name, st in rows:
        if ms <= t1:
            at_end[name] = st
    if a["measure"] == "leds_lit":
        return float(sum(1 for st in at_end.values() if st)), "harness ms; on is lit or glowing"
    if a["measure"] == "led_state":
        return float(at_end.get(a["led"], 0)), "at the phase's end"
    want = a.get("state")
    hit = next((ms for ms, name, st in rows if name == a["led"] and t0 <= ms <= t1 and
                (st == want if want is not None else st)), None)
    return (None if hit is None else float(hit - t0)), "harness ms: it calls draw() every 4 blocks (23.2 ms)"


SUBPERIOD = 0.9         # a fraction 1/k of the period correlating this well (of the period's): the tone is k x higher
MULTIPLES = range(2, 9)


def pitch(seg, hz):
    """the fundamental of samples seg, looked for within a semitone of hz: (Hz, normalised correlation, at the edge,
    k). A tone k times higher repeats at hz's period too, so the period's fractions 1/2 .. 1/8 are measured as well:
    the largest k whose 1/k correlates at least SUBPERIOD of the period's is the multiple, and Hz is k times the
    period's. (A note whose fundamental is some 13 dB weaker than its second harmonic reads as an octave up.)"""
    if len(seg) < 4000:
        return None, 0.0, False, 1
    m = sum(seg) / len(seg)
    x = [v - m for v in seg]
    lag0 = HB_RATE / hz
    lo, hi = int(lag0 / 2 ** (1 / 12)) - 1, int(lag0 * 2 ** (1 / 12)) + 2
    n = len(x) - hi
    if n < 1000:
        return None, 0.0, False, 1
    e0 = sum(v * v for v in x[:n]) or 1.0

    def corr(lag):
        num = sum(x[i] * x[i + lag] for i in range(n))
        e1 = sum(v * v for v in x[lag:lag + n]) or 1.0
        return num / math.sqrt(e0 * e1)
    r = {lag: corr(lag) for lag in range(max(2, lo), hi + 1)}
    best = max(r, key=r.get)
    edge = best in (min(r), max(r))
    a, b, c = r.get(best - 1, r[best]), r[best], r.get(best + 1, r[best])
    den = a - 2 * b + c
    frac = best + (0.5 * (a - c) / den if den else 0.0)
    k = 1
    if b > 0:
        for mult in MULTIPLES:
            sub = frac / mult
            if sub < 2:
                break
            if max(corr(lag) for lag in {int(sub), int(sub) + 1}) >= SUBPERIOD * b:
                k = mult
    return k * HB_RATE / frac, b, edge, k


def multiple_name(k):
    return {2: "an octave up", 4: "two octaves up", 8: "three octaves up"}.get(k, f"{k}x the asked pitch")


# ---- what was checked, with what, and what came out

def git_state(path):
    path = Path(path)
    top = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode:
        return None
    sha = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain", "--", "."], capture_output=True,
                           text=True).stdout.strip()
    return {"commit": sha, "dirty": bool(dirty)}


def file_sha(p):
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except OSError:
        return None


def provenance(mdir):
    live = Path(os.environ.get("FM1_LIVE", Path.home() / "work/fm1-emu/target/release/fm1-live")).expanduser()
    tc = Path(os.environ["JIELI_TOOLCHAIN"]).expanduser()
    return {"module": {"dir": str(mdir), **(git_state(mdir) or {"commit": None})},
            "factory": git_state(FACTORY), "fm1_dock": git_state(DOCK),
            "fm1_live": {"path": str(live), "sha256": file_sha(live), "fm1_emu": os.environ.get("FM1_EMU")},
            "toolchain": str(tc.resolve()) if tc.exists() else None, "harness": hbsim.harness_id(),
            "python": sys.version.split()[0], "platform": f"{sys.platform} {os.uname().machine}",
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def artifacts(out):
    """every file the check made (not the harness's objects and binary): path, bytes, sha256"""
    res = []
    for p in sorted(out.rglob("*")):
        rel = p.relative_to(out)
        if not p.is_file() or rel.parts[0] == "report.json" or "obj" in rel.parts or p.name == "sim":
            continue
        res.append({"path": str(rel), "bytes": p.stat().st_size, "sha256": file_sha(p)})
    return res


def levels(wav, windows):
    """{name: (peak, rms)} of the WAV's samples in each (t0, t1) window, in seconds"""
    w = wave.open(str(wav))
    d = w.readframes(w.getnframes())
    x = struct.unpack(f"<{len(d) // 2}h", d)
    out = {}
    for name, (t0, t1) in windows.items():
        seg = x[int(t0 * 44100) * 2:int(t1 * 44100) * 2] or (0,)
        out[name] = (max(abs(v) for v in seg), math.sqrt(sum(v * v for v in seg) / len(seg)))
    return out


def ac_rms(x, a, b):
    """rms of the left channel's samples a..b (frames) with their mean taken out, and the mean"""
    seg = x[2 * a:2 * b:2] or (0,)
    mean = sum(seg) / len(seg)
    return math.sqrt(sum((v - mean) ** 2 for v in seg) / len(seg)), mean


def stops(wav, end_s):
    """does the sound stop by end_s: (ok, why, dc). Quiet, or a tail still falling at TAIL_DB_PER_S; a level that
    holds is a stuck note"""
    w = wave.open(str(wav))
    d = w.readframes(w.getnframes())
    x = struct.unpack(f"<{len(d) // 2}h", d)
    f = lambda t: int(t * 44100)
    last, dc = ac_rms(x, f(end_s - 0.5), f(end_s))
    earlier, _ = ac_rms(x, f(end_s - 2.5), f(end_s - 2.0))
    lv, ev = dbfs(last), dbfs(earlier)
    if lv <= QUIET_DBFS:
        return True, f"{lv:.1f} dBFS", dc
    rate = (ev - lv) / 2.0
    if rate >= TAIL_DB_PER_S:
        return True, f"{lv:.1f} dBFS and falling {rate:.0f} dB/s (a tail)", dc
    return False, f"{lv:.1f} dBFS, holding ({rate:+.0f} dB/s)", dc


def dbfs(v):
    return 20 * math.log10(max(v, 0.5) / 32767)


QUIET_DBFS = -60.0                  # AC rms (DC removed) of the last 0.5 s of a let-go phase: quiet
TAIL_DB_PER_S = 3.0                 # or still falling this fast over its last 2 s: a tail (reverb, delay), not a stuck note
DC_DBFS = -50.0                     # a DC offset over this in the last 0.5 s is a warning
UB_FAILS = {"nan-or-overflow-to-int", "out-of-bounds", "null", "division", "misaligned", "other"}


def check_sim(mdir, out, rep, session):
    script = hbsim.SCRIPT
    if session.get("behaviour"):
        script = out / "session-behaviour.txt"
        script.write_text(session["behaviour"])
    r = hbsim.run(mdir, script, out=out / "sim", packs=session.get("packs", ()))
    if not rep.check("sim build", r["built"], "the module's sources with sdk/host/hb_host_sim.c, ASan and UBSan"
                     if r["built"] else f"does not build on this computer (see {r['log']})"):
        return
    st = r.get("stats") or {}
    findings = hbsim.sanitizer_findings(r["sanitizer"])
    asan = [f for f in findings if f[0].startswith("asan")]
    rep.check("sim runs", r["ran"] and r["rc"] == 0 and not asan and st.get("init", 1) == 0,
              "the behaviour script to its end" if r["ran"] and r["rc"] == 0 and not asan and st.get("init") == 0 else
              f"{asan[0][0]} in {asan[0][1]}: {asan[0][2]}" if asan else
              f"init() returned {st['init']}" if st.get("init") else f"stopped (exit {r['rc']}; see {r['log']})")
    ub = [f for f in findings if f[0].startswith("ubsan")]
    bad = [f for f in ub if f[0].split()[1] in UB_FAILS]
    rep.check("undefined behaviour", not bad, "none that changes the sound" if not bad else
              "; ".join(f"{k.split()[1]} at {w}: {t}" for k, w, t in bad[:3]) + (f" (+{len(bad) - 3})" if len(bad) > 3 else ""))
    soft = [f for f in ub if f[0].split()[1] not in UB_FAILS]
    if soft:
        rep.check("undefined behaviour (fixed point)", False, "; ".join(f"{k.split()[1]} at {w}" for k, w, _ in soft[:3])
                  + (f" (+{len(soft) - 3})" if len(soft) > 3 else "") + ": wraps on the chip as on this computer, "
                  "but a compiler may assume it never happens", warn=True)
    rep.d["sanitizer"] = [{"kind": k, "where": w, "text": t} for k, w, t in findings]
    phases = {p["name"]: p for p in st.get("phases", [])}
    if not phases:
        return
    wild = [p for p in phases.values() if p["wild"]]
    rep.check("range", not wild, "nothing beyond 4x full scale" if not wild else
              f"{wild[0]['wild']} samples beyond 4x full scale (an overflow or garbage), first at "
              f"{wild[0]['first_wild_ms']} ms in '{wild[0]['name']}'")
    guard = [p for p in phases.values() if p["guard"]]
    rep.check("render stays in its buffer", not guard, "nothing written past n frames" if not guard else
              f"render() wrote past its 256 frames, first at {guard[0]['first_guard_ms']} ms in '{guard[0]['name']}'")
    over = [p for p in phases.values() if p["clip"]]
    if over:
        rep.check("headroom", False, ", ".join(f"'{p['name']}' {dbfs(p['peak']):+.1f} dBFS" for p in over)
                  + " before MASTER (the host scales and clamps after; tests/level_test.py judges real clipping)", warn=True)
    if session.get("sim") == "safety":
        rep.d["sim_behaviour"] = "skipped: " + session.get("why", "its own session")
        return
    win = lambda n, a, b: (phases[n]["start_ms"] / 1000 + a, phases[n]["start_ms"] / 1000 + b)
    tail = lambda n: (phases[n]["end_ms"] / 1000 - 0.5, phases[n]["end_ms"] / 1000)
    lv = levels(r["wav"], {"note": win("note", 0.1, 0.9), "release": tail("release"),
                           "sustained": win("sustained", 0.3, 0.9), "sustain_release": tail("sustain_release"),
                           "chord8": win("chord8", 0.1, 1.9), "all_off": tail("all_off"),
                           "steal": win("steal", 0.4, 1.9), "steal_release": tail("steal_release")})
    rep.d["sim_levels"] = {k: {"peak_dbfs": round(dbfs(p), 1), "rms_dbfs": round(dbfs(q), 1)} for k, (p, q) in lv.items()}
    sounds = lambda k: lv[k][0] >= SOUNDS
    rep.check("a note sounds", sounds("note"), f"MIDI {note_name(session.get('note', 60))}: peak {dbfs(lv['note'][0]):.1f} dBFS")
    end = lambda n: phases[n]["end_ms"] / 1000
    dcs = []

    def let_go(check, phase, after, stuck):
        ok, why, dc = stops(r["wav"], end(phase))
        dcs.append(dc)
        rep.check(check, ok, f"{why}, 3.5-4 s after {after}" + ("" if ok else f": {stuck}"))
    let_go("silent after release", "release", "the note off", "a stuck note")
    rep.check("sustain holds", sounds("sustained"), f"{dbfs(lv['sustained'][0]):.1f} dBFS with CC64 down after the "
              "note off" + ("" if sounds("sustained") else ": CC64 ignored"), warn=True)
    let_go("silent after sustain", "sustain_release", "CC64 up", "a note stuck under the pedal")
    rep.check("a chord sounds", sounds("chord8"), f"{len(session.get('chord', range(8)))} notes: peak {dbfs(lv['chord8'][0]):.1f} dBFS")
    ok, why, dc = stops(r["wav"], end("all_off"))
    rep.check("all notes off", ok, f"{why}, 3.5-4 s after CC123" + ("" if ok else
              ": CC123 ignored (the host leaves it to the module)"), warn=True)
    rep.check("voice stealing", sounds("steal"), f"sixteen notes held: peak {dbfs(lv['steal'][0]):.1f} dBFS")
    let_go("silent after stealing", "steal_release", "all sixteen let go", "a voice stuck after stealing")
    leds = out / "sim" / "sim-leds.txt"
    rows = leds.read_text().splitlines() if leds.is_file() else []
    wrong = [x for x in rows if x.endswith((" audio", " bad"))]
    if wrong:
        rep.check("LEDs", False, f"{len(wrong)} LED calls from the audio interrupt or out of range, first: "
                  f"'{wrong[0]}' (docs/panel.md; all in sim/sim-leds.txt)", warn=True)
    worst_dc = max(dcs, key=abs)
    if dbfs(abs(worst_dc)) > DC_DBFS:
        rep.check("DC offset", False, f"{worst_dc:+.0f} ({dbfs(abs(worst_dc)):.1f} dBFS) when silent: the host's "
                  "output and the next effect get it too", warn=True)


def check_emu(mdir, modname, out, rep, session, base):
    if session:
        rep.d["session"] = session.get("why", "its own (config/sessions.json)")
    r, secs = run([sys.executable, DOCK / "tools" / "build.py", "--no-package", "--only", "--modules", str(mdir)],
                  out / "host.log")
    if not rep.check("host image", r.returncode == 0,
                     f"the host with {modname} alone in slot 1, in {secs:.0f} s" if r.returncode == 0 else
                     why_failed(r, out / "host.log")):
        return
    emu = out / "emu"
    delay = int(session.get("delay_ms", 0))
    for attempt in range(2):            # a module that starts late (OBERVAVE: 2.4 s of init) is played again, later
        r, secs = run([sys.executable, DOCK / "tools" / "dock.py", "emu", "--bin", DOCK / "build" / "fm1-dock_xip.bin",
                       "--ms", RUN_MS + delay, "--keys", PICK + "," + shifted(session.get("play", PLAY), delay),
                       "--out", emu], out / "emu.log")
        if r.returncode or not (emu / "audio.wav").exists():
            break
        log = (emu / "log.txt").read_text(errors="replace")
        t = re.search(r"^(\d+) started 00000001$", log, re.M)
        late = int(t[1]) - READY_BY if t else 0
        if attempt or late <= delay:
            break
        delay = late + 200
    if not rep.check("boots", r.returncode == 0 and (emu / "audio.wav").exists(),
                     f"fm1-live, {RUN_MS + delay} ms in {secs:.1f} s: {shown(emu / 'audio.wav')}"
                     + (f"; played {delay} ms later, after the module started" if delay else "")
                     if r.returncode == 0 else why_failed(r, out / "emu.log")):
        return
    rep.d["delay_ms"] = delay
    m = re.search(r"active module (\d+); render: last \d+ ticks \([\d.]+ %\), worst (\d+) \(([\d.]+) %\), "
                  r"(\d+) overruns, (\d+) blocks", log)
    started = re.search(rf"^\d+ started 00000001\n\d+ {re.escape(modname)}$", log, re.M)
    if not rep.check("loads", bool(m and m[1] == "1" and started),
                     f"the host picked {modname} (slot 1)" if m and m[1] == "1" else
                     f"the host did not run {modname}: {log.strip().splitlines()[-4:]}"):
        return
    worst, overruns, blocks = float(m[3]), int(m[4]), int(m[5])
    rep.d["cpu"] = {"worst_ticks": int(m[2]), "worst_pct": worst, "overruns": overruns, "blocks": blocks,
                    "gate_pct": CPU_GATE, "ratio_assumed": "1.5-2x on the FM-1 (unmeasured)"}
    strikes = re.search(r"strikes: (.*)", log)
    rep.check("no strikes", strikes and strikes[1].strip() == "none",
              f"strikes: {strikes[1].strip() if strikes else '(no line in the log)'}")
    rep.check("no overruns", overruns == 0, f"{overruns} of {blocks} blocks late")
    if base is None:
        rep.check("cpu", worst <= CPU_GATE, f"worst block {worst:.1f} % in fm1-emu (gate {CPU_GATE:.0f} %; "
                  f"~{worst * 1.5:.0f}-{worst * 2:.0f} % on an FM-1, unmeasured)")
    else:
        rep.check("cpu", worst <= base + 1.0, f"worst block {worst:.1f} % in fm1-emu; its baseline {base:.1f} % "
                  f"(over the {CPU_GATE:.0f} % gate before the factory: it may not get worse)")
    w = wave.open(str(emu / "audio.wav"))
    d = w.readframes(w.getnframes())
    frames = struct.unpack(f"<{len(d) // 2}h", d)
    levels = {}
    for what, (t0, t1) in WINDOWS.items():
        p = peak(frames, t0 + delay / 1000, t1 + delay / 1000)
        levels[what] = p
        rep.check(f"sounds: {what}", p >= SOUNDS, f"peak {p} ({20 * math.log10(max(p, 1) / 32767):.1f} dBFS)"
                  f" at {t0 + delay / 1000:.1f}-{t1 + delay / 1000:.1f} s")
    rep.d["levels"] = levels


def markdown(results):
    """the run's summary: a line per module, and every failed check"""
    out = ["## Module check", "", "| Module | Result | Deploy file | RAM | Worst block (emu) | Peak |",
           "| --- | --- | --- | --- | --- | --- |"]
    for r in results:
        sz, cpu = r.get("size", {}), r.get("cpu", {})
        peak_ = max(r.get("levels", {}).values(), default=None)
        out.append(f"| {r.get('name', r['module'])} (`modules/{r['module']}`) | {'ready' if r['ok'] else '**FAIL**'} | "
                   + (f"{sz['file'] / 1024:.1f} KiB | {sz['ram'] / 1024:.1f} KiB | " if sz else "– | – | ")
                   + (f"{cpu['worst_pct']:.1f} % | " if cpu else ("build only | " if r.get('emu') else "– | "))
                   + (f"{20 * math.log10(max(peak_, 1) / 32767):.1f} dBFS |" if peak_ is not None else "– |"))
    fails = [(r["module"], c) for r in results for c in r["checks"] if not c["ok"]]
    if fails:
        out += ["", "### Failed checks", ""] + [f"- `{m}` {c['check']}: {c['why']}" for m, c in fails]
    out += ["", f"CPU gate {CPU_GATE:.0f} % of a block in fm1-emu; the FM-1 costs an unmeasured 1.5-2x that. "
            "Every module stays untested until it plays on a real FM-1.", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("names", nargs="*", help="modules/<NAME>, or a module directory's path")
    ap.add_argument("--dock", action="store_true", help="NAME and --changed are fm1-dock's own modules")
    ap.add_argument("--changed", metavar="REF", help="the modules a diff against REF touches")
    ap.add_argument("--list-changed", metavar="REF", help="print the modules a diff against REF touches, and stop")
    ap.add_argument("--no-emu", action="store_true")
    ap.add_argument("--out", type=Path, default=FACTORY / "build" / "check")
    ap.add_argument("--markdown", type=Path, help="append a Markdown summary to this file")
    a = ap.parse_args()
    if a.list_changed:
        print("\n".join(changed(a.list_changed, a.dock)))
        return
    names = a.names + (changed(a.changed, a.dock) if a.changed else [])
    if not names:
        if a.changed:
            print("check_module: no module changed")
            return
        raise SystemExit("check_module: no modules (name some, or --changed REF)")
    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    baseline = {k: v for k, v in baseline.items() if not k.startswith("_")}
    results = [check_module(n, a.out.resolve(), emu=not a.no_emu, baseline=baseline, dock=a.dock)
               for n in dict.fromkeys(names)]
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "summary.json").write_text(json.dumps(results, indent=2) + "\n")
    bad = [r["module"] for r in results if not r["ok"]]
    if a.markdown:
        with open(a.markdown, "a") as f:
            f.write(markdown(results))
    print(f"\n{len(results) - len(bad)} of {len(results)} modules ready" + (f"; failed: {', '.join(bad)}" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
