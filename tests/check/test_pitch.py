# SPDX-License-Identifier: GPL-3.0-only
"""tools/check_module.py's pitch measurement (level 5, [[accept]] kind = "pitch") on synthetic tones: in tune passes,
an octave (or any multiple) up or down does not. No toolchain, no module: only the measurement. Needs FM1_DOCK (the
check imports fm1-dock's tools).

  python3 -m unittest discover -s tests/check -v"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import check_module as cm  # noqa: E402

R = cm.HB_RATE


def tone(*parts, secs=0.8, amp=8000):
    """the sum of (shape, Hz, gain) parts, as the check reads a note: int samples at the FM-1's rate"""
    shapes = {"sine": lambda p: math.sin(2 * math.pi * p), "saw": lambda p: 2 * (p % 1) - 1,
              "square": lambda p: 1.0 if p % 1 < 0.5 else -1.0, "tri": lambda p: 4 * abs((p % 1) - 0.5) - 1}
    return [int(amp * sum(g * shapes[s](hz * i / R) for s, hz, g in parts)) for i in range(int(secs * R))]


def cents(f, hz):
    return 1200 * math.log2(f / hz)


class InTune(unittest.TestCase):
    def assertInTune(self, seg, hz, within=3.0):
        f, corr, edge, k = cm.pitch(seg, hz)
        self.assertEqual(k, 1, f"read as {k}x ({f:.2f} Hz)")
        self.assertFalse(edge)
        self.assertGreaterEqual(corr, 0.8)
        self.assertLess(abs(cents(f, hz)), within, f"{f:.2f} Hz")

    def test_shapes_at_a4(self):
        for shape in ("sine", "saw", "square", "tri"):
            with self.subTest(shape=shape):
                self.assertInTune(tone((shape, 440, 1)), 440)

    def test_across_the_keyboard(self):
        for midi in (33, 45, 57, 69, 81, 93, 105):              # A1 .. A7
            hz = 440 * 2 ** ((midi - 69) / 12)
            with self.subTest(midi=midi, shape="sine"):
                self.assertInTune(tone(("sine", hz, 1)), hz)
            if midi < 105:          # a naive (aliased) saw at A7, 12.5 samples a period, correlates 0.78: under 0.8
                with self.subTest(midi=midi, shape="saw"):
                    self.assertInTune(tone(("saw", hz, 1)), hz)

    def test_an_organ_with_an_octave_above(self):
        self.assertInTune(tone(("sine", 440, 1), ("sine", 880, 0.7), ("sine", 1320, 0.4)), 440)

    def test_two_detuned_voices(self):
        self.assertInTune(tone(("saw", 440 * 2 ** (2 / 1200), 0.5), ("saw", 440 * 2 ** (-2 / 1200), 0.5)), 440)


class Wrong(unittest.TestCase):
    def test_multiples_are_named(self):
        for mult, shapes in ((2, ("sine", "saw", "square")), (3, ("sine", "saw")), (4, ("sine", "saw")), (8, ("sine",))):
            for shape in shapes:
                with self.subTest(mult=mult, shape=shape):
                    f, corr, edge, k = cm.pitch(tone((shape, 440 * mult, 1)), 440)
                    self.assertEqual(k, mult)
                    self.assertLess(abs(cents(f, 440 * mult)), 3)

    def test_a_high_multiple_still_fails(self):
        """an aliased saw 8x up (3520 Hz, 12.5 samples a period) may be named 4x: wrong name, right verdict"""
        self.assertGreater(cm.pitch(tone(("saw", 3520, 1)), 440)[3], 1)

    def test_multiples_of_other_notes(self):
        for hz in (110, 261.63, 1046.5):
            with self.subTest(hz=hz):
                self.assertEqual(cm.pitch(tone(("saw", 2 * hz, 1)), hz)[3], 2)

    def test_an_octave_down_fails(self):
        f, corr, edge, k = cm.pitch(tone(("sine", 220, 1)), 440)
        self.assertTrue(corr < 0.8 or edge)

    def test_a_semitone_off_is_measured(self):
        f, corr, edge, k = cm.pitch(tone(("saw", 440 * 2 ** (50 / 1200), 1)), 440)
        self.assertEqual(k, 1)
        self.assertAlmostEqual(cents(f, 440), 50, delta=3)

    def test_the_documented_limit(self):
        """a fundamental 20 dB under its second harmonic reads as an octave up (pitch()'s docstring says so)"""
        self.assertEqual(cm.pitch(tone(("sine", 440, 0.1), ("sine", 880, 1)), 440)[3], 2)
        self.assertEqual(cm.pitch(tone(("sine", 440, 0.3), ("sine", 880, 1)), 440)[3], 1)   # -10 dB: still 440

    def test_short_or_silent(self):
        self.assertEqual(cm.pitch([0] * 100, 440)[:2], (None, 0.0))
        self.assertEqual(cm.pitch([0] * 40000, 440)[3], 1)


if __name__ == "__main__":
    unittest.main()
