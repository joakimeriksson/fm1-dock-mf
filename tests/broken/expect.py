#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The module factory's own test: each module in tests/broken must fail tools/check_module.py, and fail the
check that names its bug (a check that passes broken modules is no check); the control, the same synth without a
bug, must pass every check, its spec's included (a check that fails everything is no check either).

The seven broken against a spec (level 5) must fail that check alone: each is the control with one bug, so any other
failure means the fixture is broken, not the module. `slow` and the control need fm1-emu (FM1_LIVE): without it
this test fails, unless --no-emu says to skip them, which it prints.

  tests/broken/expect.py [--no-emu]"""
import json
import os
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
EXPECT = {      # the module: the check that must fail, a word its message must have, whether it fails alone, emu
    "nan": ("undefined behaviour", "nan", False, False),
    "overflow": ("range", "beyond 4x full scale", False, False),
    "stuck": ("silent after release", "stuck note", False, False),
    "octave": ("accept: tuning, A4", "an octave up", True, False),
    "quiet": ("accept: level at velocity 100", "the spec's -15.0", True, False),
    "carry": ("accept: level at velocity 100, default panel", "the spec's -15.0", True, False),
    "fat": ("accept: RAM budget", "of the spec's 16 KiB", True, False),
    "bloat": ("accept: flash budget", "of the spec's 16 KiB", True, False),
    "slow": ("accept: CPU budget", "the spec's budget 10 %", True, True),
    "drift": ("accept: repeat steps every 120 ms", "the spec's 120.0", True, False),
}
CONTROL = ("accept: RAM budget", "accept: flash budget", "accept: CPU budget", "accept: tuning, A4",
           "accept: level at velocity 100", "accept: repeat steps every 120 ms")
out = FACTORY / "build" / "check-broken"
skip_emu = "--no-emu" in sys.argv[1:]
live = Path(os.environ.get("FM1_LIVE", Path.home() / "work/fm1-emu/target/release/fm1-live")).expanduser()
emu = [n for n, e in EXPECT.items() if e[3]] + ["control"]
if not skip_emu and not live.is_file():
    print(f"FAIL {', '.join(emu)}: fm1-live is not at {live} (FM1_LIVE): they need it; --no-emu skips them")
    sys.exit(1)


def check(names, *flags):
    subprocess.run([sys.executable, str(FACTORY / "tools" / "check_module.py"), *flags, "--out", str(out),
                    *[str(HERE / n) for n in names]], cwd=FACTORY)


check([n for n, e in EXPECT.items() if not e[3]], "--no-emu")
if not skip_emu:
    check(emu)
bad = 0
for name, (want, word, alone, needs_emu) in EXPECT.items():
    if needs_emu and skip_emu:
        print(f"SKIP {name}: --no-emu")
        continue
    r = json.loads((out / name / "report.json").read_text())
    c = next((c for c in r["checks"] if c["check"] == want), None)
    others = [o["check"] for o in r["checks"] if not o["ok"] and not o.get("warn") and o["check"] != want]
    ok = not r["ok"] and c is not None and not c["ok"] and word in c["why"] and not (alone and others)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: " + (f"{'passes' if c['ok'] else 'fails'} '{want}': {c['why']}" if c
                                                    else f"no check '{want}'") +
          (f"; and fails {others} too (a broken fixture)" if alone and others else ""))
    bad += not ok
if skip_emu:
    print("SKIP control: --no-emu")
else:
    r = json.loads((out / "control" / "report.json").read_text())
    failed = [c["check"] for c in r["checks"] if not c["ok"] and not c.get("warn")]
    missing = [w for w in CONTROL if w not in {c["check"] for c in r["checks"]}]
    ok = r["ok"] and not failed and not missing
    print(f"{'ok  ' if ok else 'FAIL'} control: " + ("passes every check, " + ", ".join(CONTROL) if ok else
          f"fails {failed}" + (f", never ran {missing}" if missing else "")))
    bad += not ok
sys.exit(1 if bad else 0)
