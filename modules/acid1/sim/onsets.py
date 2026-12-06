#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""ACID1's step timing, measured in a harness WAV (tools/hbsim.py's sim.wav): the note onsets, their spacing and their
error against a grid of steps. Standard library only.

An onset: a 32-frame window whose RMS is more than --rise-db (10) over the loudest of the 8 windows before it and over
--floor-db (-50 dBFS), refined to the first frame there above twice the level before; then nothing for --holdoff
(0.75) of a step. Slides and ties have no attack: time a pattern of plain NOTE steps.

The grid: a step is RATE * 15 / BPM frames (a sixteenth). RATE is the module's 44 117.647 frames a second for INT
(the sequencer's own tempo); give --rate 44100 for EXT under the harness's MIDI clock (tools/hbsim.py makes its clock
from 44 100 frames a second). The grid is anchored at the first onset (or --start-ms); with --bpm2 B --at-ms T it
changes to B at T, anchored again at the first onset after T. The harness's script times are ms of 44.1 frames.

  python3 modules/acid1/sim/onsets.py build/hbsim/seq_steps/sim.wav --bpm 125 --from-ms 10000 --to-ms 17680
  python3 modules/acid1/sim/onsets.py build/hbsim/song_int/sim.wav --bpm 125 --from-ms 3500 --to-ms 17000
  python3 modules/acid1/sim/onsets.py build/hbsim/song_ext/sim.wav --rate 44100 --bpm 100 --bpm2 140 --at-ms 9500 \\
      --from-ms 3500 --to-ms 12000 --tol 256

Prints each onset (frame, spacing, grid step, error, a rough frequency from zero crossings over up to 2048 frames),
then the mean spacing, the worst |error| in frames and ms, the drift (the last onset's error minus the first's), the
count, and grid steps missed or doubled. Exits 1 if the worst error is over --tol frames (default 44: 1 ms), or a step
is missed or doubled.
"""
import argparse
import math
import struct
import sys
import wave

WIN = 32


def read_left(path):
    w = wave.open(path, "rb")
    nch, sw, n = w.getnchannels(), w.getsampwidth(), w.getnframes()
    raw = w.readframes(n)
    if sw == 2:
        x = struct.unpack(f"<{len(raw) // 2}h", raw)
        full = 32768.0
    elif sw == 4:
        x = struct.unpack(f"<{len(raw) // 4}i", raw)
        full = 2147483648.0
    elif sw == 1:
        x = [b - 128 for b in raw]
        full = 128.0
    else:
        sys.exit(f"{path}: {8 * sw}-bit samples: not handled")
    return [v / full for v in x[::nch]]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("wav")
    ap.add_argument("--bpm", type=float, required=True)
    ap.add_argument("--rate", type=float, default=44117.647, help="frames a second of the grid (44100: EXT, harness)")
    ap.add_argument("--start-ms", type=float, help="the grid's anchor (default: the first onset)")
    ap.add_argument("--bpm2", type=float)
    ap.add_argument("--at-ms", type=float)
    ap.add_argument("--from-ms", type=float, default=0.0)
    ap.add_argument("--to-ms", type=float)
    ap.add_argument("--tol", type=float, default=44.0, help="frames")
    ap.add_argument("--rise-db", type=float, default=10.0)
    ap.add_argument("--floor-db", type=float, default=-50.0)
    ap.add_argument("--holdoff", type=float, default=0.75, help="of a step")
    a = ap.parse_args()

    x = read_left(a.wav)
    lo = int(a.from_ms * 44.1)
    hi = len(x) if a.to_ms is None else min(len(x), int(a.to_ms * 44.1))
    step1 = a.rate * 15.0 / a.bpm
    step2 = a.rate * 15.0 / a.bpm2 if a.bpm2 else step1
    at = int(a.at_ms * 44.1) if a.at_ms is not None else None
    floor = 10 ** (a.floor_db / 20)
    rise = 10 ** (a.rise_db / 20)

    nw = (hi - lo) // WIN
    rms = [math.sqrt(sum(v * v for v in x[lo + k * WIN:lo + (k + 1) * WIN]) / WIN) for k in range(nw)]
    onsets, hold = [], -1
    for k in range(1, nw):
        f0 = lo + k * WIN
        if f0 < hold:
            continue
        before = max(rms[max(0, k - 8):k])
        if rms[k] > floor and rms[k] > before * rise:
            thr = max(2 * before, floor)
            f = next((i for i in range(f0 - WIN, f0 + WIN) if abs(x[i]) > thr), f0)
            onsets.append(f)
            hold = f + a.holdoff * (step2 if at is not None and f >= at else step1)
    if not onsets:
        sys.exit("no onsets")

    anchor1 = a.start_ms * 44.1 if a.start_ms is not None else onsets[0]
    anchor2 = next((f for f in onsets if at is not None and f >= at), None)
    rows, errs, bad = [], [], []
    last_n, last_seg = None, None
    for i, f in enumerate(onsets):
        seg2 = anchor2 is not None and f >= anchor2
        anc, st = (anchor2, step2) if seg2 else (anchor1, step1)
        n = round((f - anc) / st)
        e = f - (anc + n * st)
        if last_n is not None and seg2 == last_seg:
            if n == last_n:
                bad.append(f"doubled at step {n} (frame {f})")
            elif n > last_n + 1:
                bad.append(f"{n - last_n - 1} step(s) missed before step {n} (frame {f})")
        last_n, last_seg = n, seg2
        end = min(f + 2048, onsets[i + 1] if i + 1 < len(onsets) else hi, len(x))
        zc = sum(1 for j in range(f + 1, end) if x[j - 1] <= 0 < x[j])
        hz = zc * a.rate / (end - f) if end > f else 0.0
        rows.append((f, f - onsets[i - 1] if i else 0, ("B" if seg2 else "A") + str(n), e, hz))
        errs.append(e)

    print(f"{'frame':>9} {'spacing':>8} {'step':>6} {'error':>8} {'~Hz':>7}")
    for f, d, n, e, hz in rows:
        print(f"{f:9d} {d:8d} {n:>6} {e:8.1f} {hz:7.1f}")
    worst = max(abs(e) for e in errs)
    sp = [r[1] for r in rows[1:]]
    print(f"onsets {len(onsets)}; mean spacing {sum(sp) / len(sp) if sp else 0:.2f} frames "
          f"(grid {step1:.2f}{f' then {step2:.2f}' if a.bpm2 else ''}); worst |error| {worst:.1f} frames "
          f"({worst * 1000 / a.rate:.2f} ms); drift {errs[-1] - errs[0]:+.1f} frames; tolerance {a.tol:.0f}")
    for b in bad:
        print("  " + b)
    sys.exit(0 if worst <= a.tol and not bad else 1)


if __name__ == "__main__":
    main()
