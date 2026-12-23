# SPDX-License-Identifier: GPL-3.0-only
# KITBOX's [[targets]] measured from the harness's renders (pure Python, nothing the check runs):
#   tools/hbsim.py modules/kitbox modules/kitbox/sim/kit.txt --out build/hbsim-kit
#   tools/hbsim.py modules/kitbox modules/kitbox/sim/accent.txt --out build/hbsim-acc
#   python3 -I modules/kitbox/sim/measure.py build
# The 808 kick's f0 (zero crossings 20-200 ms after it), the 808 snare's resonators (a DFT of its first 50 ms), the
# clap's strikes and tail (a 1 ms peak envelope), the cowbell's two squares, and the accent against velocity 99.
import json, math, struct, sys, wave
from pathlib import Path

B = Path(sys.argv[1] if len(sys.argv) > 1 else "build")
w = wave.open(str(B / "hbsim-kit" / "sim.wav"))
SR = w.getframerate()
ch = w.getnchannels()
raw = w.readframes(w.getnframes())
x = struct.unpack(f"<{len(raw) // 2}h", raw)
L = [(x[i] + x[i + 1]) / 2 for i in range(0, len(x), ch)] if ch == 2 else list(x)
print(f"sim.wav: {SR} Hz, {ch} ch, {len(L) / SR:.2f} s")


def onset(t_ms, thr=200):
    a = int((t_ms - 20) * SR / 1000)
    for i in range(a, a + SR // 5):
        if abs(L[i]) > thr:
            return i
    return None


def dft_peaks(seg, f0, f1, step=1.0, n=2):
    win = [0.5 - 0.5 * math.cos(2 * math.pi * i / (len(seg) - 1)) for i in range(len(seg))]
    s = [a * b for a, b in zip(seg, win)]
    spec = []
    f = f0
    while f <= f1:
        w_ = 2 * math.pi * f / SR
        re = sum(v * math.cos(w_ * i) for i, v in enumerate(s))
        im = sum(v * math.sin(w_ * i) for i, v in enumerate(s))
        spec.append((f, math.hypot(re, im)))
        f += step
    loc = [spec[i] for i in range(1, len(spec) - 1) if spec[i][1] > spec[i - 1][1] and spec[i][1] >= spec[i + 1][1]]
    return sorted(loc, key=lambda p: -p[1])[:n], spec


# 808 kick (note 36, velocity 127 at 1700 ms): zero crossings 20-200 ms after the onset
o = onset(1700)
seg = L[o + int(0.020 * SR):o + int(0.200 * SR)]
zc = [i for i in range(1, len(seg)) if seg[i - 1] < 0 <= seg[i]]
f_kick = (len(zc) - 1) / ((zc[-1] - zc[0]) / SR)
seg2 = L[o + int(0.020 * SR):o + int(0.060 * SR)]
zc2 = [i for i in range(1, len(seg2)) if seg2[i - 1] < 0 <= seg2[i]]
print(f"808 kick f0, 20-200 ms after its onset: {f_kick:.1f} Hz ({len(zc) - 1} periods); 20-60 ms: "
      f"{(len(zc2) - 1) / ((zc2[-1] - zc2[0]) / SR):.1f} Hz")

# 808 snare (note 38, velocity 127 at 4100 ms): a DFT of its first 50 ms, 150-600 Hz
o = onset(4100)
pk, _ = dft_peaks(L[o:o + int(0.050 * SR)], 150, 600, 2.0, 2)
print("808 snare resonators, first 50 ms: " + ", ".join(f"{f:.0f} Hz" for f, _ in sorted(pk)))
pk, _ = dft_peaks(L[o + int(0.010 * SR):o + int(0.110 * SR)], 150, 600, 1.0, 2)
print("808 snare resonators, 10-110 ms: " + ", ".join(f"{f:.0f} Hz" for f, _ in sorted(pk)))

# 808 clap (note 39, velocity 127 at 5300 ms): its strikes and its tail, from a 1 ms peak envelope
o = onset(5300, 100)
ms = SR // 1000
env = [max(abs(v) for v in L[o + k * ms:o + (k + 1) * ms]) for k in range(400)]
peak = max(env)
strikes = [0]
for k in range(2, 60):
    if env[k] > 1.6 * min(env[k - 3:k]) and env[k] > env[k - 1] and env[k] > 0.3 * peak and k - strikes[-1] > 5:
        strikes.append(k)
print(f"808 clap strikes at {strikes} ms after its onset: gaps {[b - a for a, b in zip(strikes, strikes[1:])]} ms")
last = strikes[-1]
lp = max(env[last:last + 5])
t43 = next((k - last for k in range(last, 400) if env[k] < lp * 10 ** (-43 / 20)), None)
t20 = next((k - last for k in range(last, 400) if env[k] < lp * 10 ** (-20 / 20)), None)
print(f"808 clap tail after its last strike: -20 dB in {t20} ms, -43 dB in {t43} ms (1 ms peak envelope)")

# cowbell (note 56, velocity 127 at 20900 ms): its two squares' fundamentals, 300-1000 Hz, 20-220 ms
o = onset(20900, 100)
pk, _ = dft_peaks(L[o + int(0.020 * SR):o + int(0.220 * SR)], 300, 1000, 2.0, 2)
print("cowbell fundamentals: " + ", ".join(f"{f:.0f} Hz" for f, _ in sorted(pk)))

# the accent (sim/accent.txt): peaks in each phase
p = B / "hbsim-acc" / "sim.json"
if p.exists():
    st = json.loads(p.read_text())
    ph = {q["name"]: q["peak"] for q in (st.get("phases") or st.get("stats", {}).get("phases", []))}
    db = lambda a, b: 20 * math.log10(ph[a] / ph[b])
    for kit, names in (("808 kit", "skh"), ("909 kit", "SKH")):
        print(kit + " peaks: " + "; ".join(f"{n}: 100 vs 99 {db(n + '100', n + '99'):+.1f} dB, 127 vs 99 "
                                           f"{db(n + '127', n + '99'):+.1f} dB" for n in names))
    # and the rms of each hit's first 50 ms (the hats' single peaks swing with the metal bank's phase)
    wa = wave.open(str(B / "hbsim-acc" / "sim.wav"))
    ra = wa.readframes(wa.getnframes())
    xa = struct.unpack(f"<{len(ra) // 2}h", ra)
    A = [(xa[i] + xa[i + 1]) / 2 for i in range(0, len(xa), 2)]
    T = {"s": 500, "k": 3500, "h": 6500, "S": 9500, "K": 12500, "H": 15500}

    def rms(t_ms):
        a = int(t_ms * SR / 1000)
        seg = A[a:a + int(0.250 * SR)]
        o = next(i for i, v in enumerate(seg) if abs(v) > 100)
        seg = seg[o:o + int(0.050 * SR)]
        return math.sqrt(sum(v * v for v in seg) / len(seg))
    for kit, names in (("808 kit", "skh"), ("909 kit", "SKH")):
        out = []
        for n in names:
            r99, r100, r127 = rms(T[n]), rms(T[n] + 1000), rms(T[n] + 2000)
            out.append(f"{n}: 100 vs 99 {20 * math.log10(r100 / r99):+.1f} dB, 127 vs 99 {20 * math.log10(r127 / r99):+.1f} dB")
        print(kit + " rms (50 ms): " + "; ".join(out))
