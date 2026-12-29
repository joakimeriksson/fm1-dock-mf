#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Measure a harness render: the factory's own tool for a spec's [[targets]] that tools/check_module.py does not
measure (a pitch over a window, spectral peaks, onset gaps, a decay). It reads hbsim.py's render and writes nothing,
so the builder, the fixer and the reviewer may run it in their sandbox, as they run the check: a target is then
measured, with this command named, instead of estimated.

  tools/measure.py OUT level  WINDOW                         peak and AC rms, in dBFS
  tools/measure.py OUT f0     WINDOW                         the fundamental, from upward zero crossings
  tools/measure.py OUT peaks  WINDOW [--lo HZ] [--hi HZ] [--n N]   the strongest spectral peaks, in Hz and dB
  tools/measure.py OUT onsets WINDOW                         onsets and their gaps (the check's detector)
  tools/measure.py OUT decay  WINDOW [--db DB]               ms from the window's peak until the level stays DB under it

OUT is hbsim.py's --out directory (sim.wav, and sim.json for --phase) or a .wav. WINDOW is --phase NAME (a phase of
the script, as the check's [[accept]] measures name them), --at MS0 MS1 (the script's ms), or both: --at is then
from the phase's start. Positions are the harness's (the script's ms: 44 100 frames a second); durations and Hz are
the module's own (its frames at 24 MHz / 544, as on the FM-1), as the check counts them. The left channel is
measured. Prints one JSON object; exits 2 with a reason when it cannot measure."""
import argparse
import cmath
import json
import math
import struct
import sys
import wave
from pathlib import Path

HB_RATE = 24e6 / 544                                        # the module's frames a second (the WAV says 44100)
SCRIPT_FPMS = 44.1                                          # the harness's frames a script ms
ONSET_HI, ONSET_LO = 10 ** (-12 / 20), 10 ** (-18 / 20)     # as tools/check_module.py
HOP = 128
MAX_PEAK_FRAMES = 22050                                     # peaks: at most the first 0.5 s of the window


class Unmeasurable(Exception):
    pass


def dbfs(v):
    return 20 * math.log10(max(v, 0.5) / 32767)


def load(out):
    p = Path(out)
    wav = p if p.suffix == ".wav" else p / "sim.wav"
    if not wav.is_file():
        raise Unmeasurable(f"no render at {wav}: run hbsim.py with --out first")
    with wave.open(str(wav)) as w:
        if w.getsampwidth() != 2:
            raise Unmeasurable(f"{wav}: 16-bit PCM only")
        raw = w.readframes(w.getnframes())
        ch = w.getnchannels()
    x = list(struct.unpack(f"<{len(raw) // 2}h", raw))[::ch]
    phases = []
    js = wav.parent / "sim.json"
    if js.is_file():
        phases = (json.loads(js.read_text()) or {}).get("phases", [])
    return x, phases


def window(x, phases, phase, at):
    """(first frame, end frame, a note of the window) of the render"""
    t0, t1 = 0.0, len(x) / SCRIPT_FPMS
    what = []
    if phase:
        ph = next((p for p in phases if p["name"] == phase), None)
        if not ph:
            raise Unmeasurable(f"no phase {phase} in sim.json (phases: {', '.join(p['name'] for p in phases)})")
        t0, t1 = ph["start_ms"], ph["end_ms"]
        what.append(f"phase {phase} ({t0}-{t1} ms)")
    if at:
        a0, a1 = at
        if a1 <= a0:
            raise Unmeasurable("--at: MS1 must be after MS0")
        t0, t1 = (t0 + a0, min(t1, t0 + a1)) if phase else (a0, a1)
        what.append(f"{a0}-{a1} ms" + (" from its start" if phase else ""))
    f0, f1 = int(t0 * SCRIPT_FPMS), min(int(t1 * SCRIPT_FPMS), len(x))
    if f1 - f0 < HOP:
        raise Unmeasurable(f"the window has {max(0, f1 - f0)} frames: too short to measure")
    return f0, f1, ", ".join(what) or "the whole render"


def level(seg):
    mean = sum(seg) / len(seg)
    return {"peak_dbfs": round(dbfs(max(abs(v) for v in seg)), 2),
            "rms_dbfs": round(dbfs(math.sqrt(sum((v - mean) ** 2 for v in seg) / len(seg))), 2)}


def f0(seg):
    """Hz from the upward zero crossings of the DC-removed window, with a hysteresis of 1/8 of its peak; also the
    spread of the periods, so a tone gliding or two tones beating shows"""
    mean = sum(seg) / len(seg)
    x = [v - mean for v in seg]
    h = max(abs(v) for v in x) / 8 or 1
    ups, low = [], False
    for i in range(1, len(x)):
        if x[i] < -h:
            low = True
        elif low and x[i - 1] < 0 <= x[i]:
            frac = -x[i - 1] / (x[i] - x[i - 1]) if x[i] != x[i - 1] else 0.0
            ups.append(i - 1 + frac)
            low = False
    if len(ups) < 3:
        raise Unmeasurable(f"{len(ups)} crossings in the window: no periodic tone to measure")
    periods = [b - a for a, b in zip(ups, ups[1:])]
    mean_p = (ups[-1] - ups[0]) / (len(ups) - 1)
    return {"hz": round(HB_RATE / mean_p, 2), "periods": len(periods),
            "hz_min": round(HB_RATE / max(periods), 2), "hz_max": round(HB_RATE / min(periods), 2)}


def peaks(seg, lo, hi, n):
    """the n strongest local maxima of the Hann-windowed spectrum between lo and hi Hz: a coarse grid (about 400
    bins), then each refined to 0.25 Hz. dB is relative to the strongest"""
    if not 0 < lo < hi <= HB_RATE / 2:
        raise Unmeasurable("--lo and --hi: 0 < lo < hi <= half the sample rate")
    s = seg[:MAX_PEAK_FRAMES]
    mean = sum(s) / len(s)
    win = [(v - mean) * (0.5 - 0.5 * math.cos(2 * math.pi * i / (len(s) - 1))) for i, v in enumerate(s)]

    def mag(f):
        k = -2j * math.pi * f / HB_RATE
        step = cmath.exp(k)
        z, acc = 1 + 0j, 0j
        for v in win:
            acc += v * z
            z *= step
        return abs(acc)
    grid = max((hi - lo) / 400, HB_RATE / len(s) / 4)
    fs = [lo + i * grid for i in range(int((hi - lo) / grid) + 1)]
    ms = [mag(f) for f in fs]
    cand = [i for i in range(1, len(ms) - 1) if ms[i] >= ms[i - 1] and ms[i] >= ms[i + 1]]
    cand = sorted(cand, key=lambda i: -ms[i])[:n]
    out = []
    for i in cand:
        best = max((mag(f), f) for f in (fs[i] + d * 0.25 for d in range(-int(grid * 4), int(grid * 4) + 1)))
        out.append(best)
    out.sort(reverse=True)
    top = out[0][0] if out and out[0][0] else 1
    return {"peaks": [{"hz": round(f, 2), "db": round(20 * math.log10(m / top), 1) if m else None}
                      for m, f in out], "frames": len(s)}


def onsets(seg):
    """the check's detector: the level (the largest |sample| of two hops) rises through -12 dB of the window's peak
    after it was under -18 dB; each at its first sample at or above that"""
    pk = max((abs(v) for v in seg), default=0) or 1
    hi_, lo_ = pk * ONSET_HI, pk * ONSET_LO
    out, armed = [], True
    for h in range(0, len(seg) - HOP + 1, HOP):
        lvl = max(abs(v) for v in seg[max(0, h - HOP):h + HOP])
        if armed and lvl >= hi_:
            i = next((j for j in range(max(0, h - HOP), h + HOP) if abs(seg[j]) >= hi_), h)
            if not out or i > out[-1]:
                out.append(i)
            armed = False
        elif not armed and lvl < lo_:
            armed = True
    ms = [round(i * 1000 / HB_RATE, 2) for i in out]
    return {"count": len(ms), "at_ms": ms, "gaps_ms": [round(b - a, 2) for a, b in zip(ms, ms[1:])]}


def decay(seg, db):
    """ms (module time) from the window's peak until the level (the largest |sample| of a hop) stays db under it"""
    i0 = max(range(len(seg)), key=lambda i: abs(seg[i]))
    floor = abs(seg[i0]) * 10 ** (-db / 20)
    last = i0
    for h in range(i0, len(seg), HOP):
        if max(abs(v) for v in seg[h:h + HOP]) > floor:
            last = h + HOP
    if last >= len(seg):
        raise Unmeasurable(f"still within {db} dB of its peak at the window's end: widen the window")
    return {"ms": round((last - i0) * 1000 / HB_RATE, 2), "db": db, "peak_at_ms": round(i0 * 1000 / HB_RATE, 2)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out")
    ap.add_argument("what", choices=("level", "f0", "peaks", "onsets", "decay"))
    ap.add_argument("--phase")
    ap.add_argument("--at", nargs=2, type=float, metavar=("MS0", "MS1"))
    ap.add_argument("--lo", type=float, default=20.0)
    ap.add_argument("--hi", type=float, default=2000.0)
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--db", type=float, default=40.0)
    a = ap.parse_args(argv)
    try:
        x, phases = load(a.out)
        f0_, f1_, what = window(x, phases, a.phase, a.at)
        seg = x[f0_:f1_]
        res = {"level": lambda: level(seg), "f0": lambda: f0(seg), "onsets": lambda: onsets(seg),
               "peaks": lambda: peaks(seg, a.lo, a.hi, max(1, min(a.n, 12))), "decay": lambda: decay(seg, a.db)}[a.what]()
    except Unmeasurable as e:
        print(json.dumps({"measured": False, "why": str(e)}))
        return 2
    print(json.dumps({"measured": True, "what": a.what, "window": what, **res,
                      "command": "tools/measure.py " + " ".join(argv if argv is not None else sys.argv[1:])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
