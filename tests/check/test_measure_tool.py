# SPDX-License-Identifier: GPL-3.0-only
"""tools/measure.py, the factory's own measurements of a render for a spec's [[targets]]: each on synthetic sound
whose answer is known. Positions are the harness's ms (44 100 frames a second), durations and Hz the module's
(24 MHz / 544).

  python3 -m unittest discover -s tests/check -v"""
import io
import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import measure as ms  # noqa: E402

R = ms.HB_RATE


def render(samples, phases=()):
    """a directory as hbsim.py leaves it: sim.wav (stereo, 16 bit) and sim.json"""
    d = Path(tempfile.mkdtemp())
    with wave.open(str(d / "sim.wav"), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<hh", int(v), int(v)) for v in samples))
    (d / "sim.json").write_text(json.dumps({"phases": [{"name": n, "start_ms": a, "end_ms": b} for n, a, b in phases]}))
    return d


def run(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = ms.main([str(a) for a in argv])
    return code, json.loads(out.getvalue())


def tone(hz, secs, amp=10000.0):
    return [amp * math.sin(2 * math.pi * hz * i / R) for i in range(int(secs * 44100))]


class Measures(unittest.TestCase):
    def test_f0(self):
        code, r = run(render(tone(56.0, 0.5)), "f0", "--at", 20, 200)
        self.assertEqual(code, 0)
        self.assertAlmostEqual(r["hz"], 56.0, delta=0.1)
        self.assertTrue(r["measured"])
        self.assertIn("f0 --at 20 200", r["command"])

    def test_peaks_find_two_tones_and_their_level(self):
        x = [a + b for a, b in zip(tone(238.0, 0.2), tone(476.0, 0.2, amp=2500.0))]
        code, r = run(render(x), "peaks", "--at", 0, 100, "--lo", 120, "--hi", 700, "--n", 2)
        (p1, p2) = r["peaks"]
        self.assertAlmostEqual(p1["hz"], 238.0, delta=1.0)
        self.assertAlmostEqual(p2["hz"], 476.0, delta=1.0)
        self.assertAlmostEqual(p2["db"], -12.0, delta=1.0)

    def test_onsets_of_four_strikes_10_ms_apart(self):
        x = [0.0] * 44100
        for k in range(4):                                     # bursts at 5, 15, 25, 35 ms (module time)
            i0 = int((5 + 10 * k) * R / 1000)
            for i in range(i0, i0 + 120):
                x[i] = 20000 * math.sin(i) * math.exp(-(i - i0) / 30)
        code, r = run(render(x), "onsets", "--at", 0, 60)
        self.assertEqual(r["count"], 4)
        for g in r["gaps_ms"]:
            self.assertAlmostEqual(g, 10.0, delta=0.2)

    def test_decay_to_40_db(self):
        tau = 0.030                                            # 40 dB is tau * ln(100) = 138 ms
        x = [20000 * math.exp(-i / R / tau) * math.sin(2 * math.pi * 1000 * i / R) for i in range(44100)]
        code, r = run(render(x), "decay", "--db", 40)
        self.assertAlmostEqual(r["ms"], 1000 * tau * math.log(100), delta=4.0)

    def test_level(self):
        code, r = run(render(tone(440.0, 0.3, amp=16384)), "level")
        self.assertAlmostEqual(r["peak_dbfs"], -6.02, delta=0.05)
        self.assertAlmostEqual(r["rms_dbfs"], -9.03, delta=0.1)

    def test_a_phase_window(self):
        x = [0.0] * 4410 + tone(100.0, 0.3)
        code, r = run(render(x, [("hit", 100, 400)]), "f0", "--phase", "hit")
        self.assertAlmostEqual(r["hz"], 100.0, delta=0.2)
        self.assertEqual(r["window"], "phase hit (100-400 ms)")
        code, r = run(render(x, [("hit", 100, 400)]), "f0", "--phase", "hit", "--at", 50, 250)
        self.assertEqual(r["window"], "phase hit (100-400 ms), 50.0-250.0 ms from its start")


class Unmeasurable(unittest.TestCase):
    def test_says_why_and_exits_2(self):
        silent = render([0.0] * 4410, [("a", 0, 100)])
        for argv, why in (((silent, "f0"), "no periodic tone"), ((silent, "level", "--phase", "b"), "no phase b"),
                          (("/nonexistent", "level"), "no render"), ((silent, "level", "--at", 5, 5.5), "too short"),
                          ((render(tone(100, 0.1)), "decay"), "still within")):
            code, r = run(*argv)
            self.assertEqual(code, 2, argv)
            self.assertFalse(r["measured"])
            self.assertIn(why, r["why"])

    def test_it_writes_nothing(self):
        d = render(tone(100.0, 0.2))
        before = sorted(p.name for p in d.iterdir())
        for what in ("level", "f0", "peaks", "onsets"):
            run(d, what)
        self.assertEqual(sorted(p.name for p in d.iterdir()), before)


if __name__ == "__main__":
    unittest.main()
