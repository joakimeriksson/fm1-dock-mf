# SPDX-License-Identifier: GPL-3.0-only
"""tools/check_module.py's [[accept]] kind = "measure" (level 5): the numbers it measures in a harness run's phase,
on synthetic sound and LED logs, and how a criterion is checked against them. No toolchain, no module: hbsim.run is
replaced by a run that writes what the test gives it. Needs FM1_DOCK (the check imports fm1-dock's tools).

  python3 -m unittest discover -s tests/check -v"""
import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import check_module as cm  # noqa: E402

R = cm.HB_RATE
STEP = 120e-3 * R                                   # 120 ms of the module's time, in frames


def bursts(n, every=STEP, length=3000, hz=880, amp=12000, late=None, frames=None):
    """n tone bursts (decaying sines) every `every` frames from frame 0; late: {index: extra frames}"""
    x = [0] * (frames or int(n * every + length + 10))
    for k in range(n):
        s = int(round(k * every + (late or {}).get(k, 0)))
        for i in range(length):
            if s + i < len(x):
                x[s + i] = int(amp * math.exp(-i / 900) * math.sin(2 * math.pi * hz * i / R))
    return x


def criterion(**kw):
    return dict({"kind": "measure", "what": "steps", "phase": "steps", "measure": "onset_interval_ms",
                 "want": 120.0, "tol": 0.5, "script": "0 phase lead\n1000 phase steps\n1000 on 81\n3000 end\n"}, **kw)


class Onsets(unittest.TestCase):
    def test_steps_at_120_ms(self):
        ons = cm.onsets(bursts(16))
        self.assertEqual(len(ons), 16)
        mean = (ons[-1] - ons[0]) * 1000 / R / (len(ons) - 1)
        self.assertAlmostEqual(mean, 120.0, delta=0.05)

    def test_one_late_step_is_jitter(self):
        ons = cm.onsets(bursts(16, late={8: 220}))           # 5 ms late
        gaps = [(b - a) * 1000 / R for a, b in zip(ons, ons[1:])]
        mean = (ons[-1] - ons[0]) * 1000 / R / (len(ons) - 1)
        self.assertAlmostEqual(max(abs(g - mean) for g in gaps), 5.0, delta=0.3)

    def test_a_low_saw_is_timed_to_a_period_and_its_mean_closer(self):
        hz, x = 65.41, []                                    # C2: a period of 15 ms, the phase never reset
        for i in range(int(16 * STEP)):
            t = (i % STEP) / R                               # this step's time, s
            env = min(1.0, t / 0.003) * math.exp(-t / 0.03)
            x.append(int(12000 * env * (2 * ((hz * i / R) % 1) - 1)))
        ons = cm.onsets(x)
        self.assertEqual(len(ons), 16)
        gaps = [(b - a) * 1000 / R for a, b in zip(ons, ons[1:])]
        self.assertLess(max(abs(g - 120.0) for g in gaps), 1000 / hz)         # each: within a period
        self.assertAlmostEqual((ons[-1] - ons[0]) * 1000 / R / 15, 120.0, delta=1000 / hz / 15)   # the mean

    def test_a_held_note_is_one_onset(self):
        x = [int(9000 * math.sin(2 * math.pi * 440 * i / R)) for i in range(int(R))]
        self.assertEqual(len(cm.onsets(x)), 1)

    def test_a_quieter_step_still_counts_if_it_rises_through_minus_12_db(self):
        soft = bursts(4, amp=6000)
        loud = bursts(1, amp=12000, frames=len(soft))       # the first step -9.5 dB over the others
        self.assertEqual(len(cm.onsets([a + b for a, b in zip(loud, soft)])), 4)


class Quiet(unittest.TestCase):
    def test_quiet_after_a_note(self):
        x = [int(9000 * math.sin(2 * math.pi * 440 * i / R)) if i < R / 2 else 0 for i in range(int(R * 1.5))]
        q = cm.quiet_after(x)
        self.assertGreater(q, 500)
        self.assertLess(q, 500 + cm.QUIET_WIN * 1000 / R + 1)

    def test_never_quiet(self):
        self.assertIsNone(cm.quiet_after([int(9000 * math.sin(i / 7)) for i in range(int(R))]))

    def test_silence_is_quiet_at_once(self):
        self.assertEqual(cm.quiet_after([0] * int(R)), 0.0)


class Leds(unittest.TestCase):
    LOG = "100 PLAY 2\n1500 PLAY 1\n1520 K0 1\n1600 K0 0\n1700 K2 2\n2500 PLAY 0\n"

    def m(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sim-leds.txt"
            p.write_text(self.LOG)
            return cm.led_measure(criterion(**kw), p, 1500, 2000)[0]

    def test_state_at_the_phase_end(self):
        self.assertEqual(self.m(measure="led_state", led="PLAY"), 1)
        self.assertEqual(self.m(measure="led_state", led="K0"), 0)
        self.assertEqual(self.m(measure="led_state", led="SEL"), 0)          # never set: off

    def test_how_many_are_on(self):
        self.assertEqual(self.m(measure="leds_lit"), 2)                      # PLAY lit, K2 glowing; K0 off again

    def test_time_to_a_change(self):
        self.assertEqual(self.m(measure="led_after_ms", led="K0", state=1), 20)

    def test_release_is_not_the_last_phase(self):
        self.LOG = "1500 PLAY 1\n1600 K0 2\n2000 K2 1\n2000 release\n2000 PLAY 0\n2000 K0 0\n2000 K2 0\n"
        self.assertEqual(self.m(measure="led_state", led="K0"), 2)
        self.assertEqual(self.m(measure="leds_lit"), 3)                      # (K2's, in the last ms before it, counts)

    def test_off_before_release_is_off(self):
        self.LOG = "1500 PLAY 1\n2000 PLAY 0\n2000 release\n"
        self.assertEqual(self.m(measure="led_state", led="PLAY"), 0)
        self.assertEqual(self.m(measure="led_after_ms", led="PLAY", state=1), 0)
        self.assertIsNone(self.m(measure="led_after_ms", led="K5"))


class Criterion(unittest.TestCase):
    def test_a_good_criterion(self):
        self.assertIsNone(cm.measure_problem(criterion()))
        self.assertIsNone(cm.measure_problem(criterion(want=None, tol=None, max=125)))

    def test_what_a_criterion_needs(self):
        self.assertIn("script", cm.measure_problem(criterion(script="")))
        self.assertIn("no phase steps", cm.measure_problem(criterion(script="0 phase lead\n100 end\n")))
        self.assertIn("measure: one of", cm.measure_problem(criterion(measure="vibes")))
        self.assertIn("led:", cm.measure_problem(criterion(measure="led_state")))
        self.assertIn("want and tol", cm.measure_problem(criterion(want=None, tol=None)))
        self.assertIn("want and tol", cm.measure_problem(criterion(tol=-1)))
        self.assertIn("state:", cm.measure_problem(criterion(measure="led_after_ms", led="PLAY", state=3)))

    def test_a_bad_criterion_fails_the_spec(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec.toml").write_text('[[accept]]\nkind = "measure"\nwhat = "x"\nphase = "p"\n')
            rep = cm.Report("t", Path(d))
            cm.read_spec(Path(d), rep)
        (c,) = [c for c in rep.d["checks"] if c["check"] == "spec"]
        self.assertFalse(c["ok"])
        self.assertIn("script", c["why"])


class Checked(unittest.TestCase):
    """check_measures end to end, with the harness run replaced: the spec's script is run once per text, from a
    fresh init each, and each criterion passes or fails on its own number"""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.scripts = []
        self.real = cm.hbsim.run
        cm.hbsim.run = self.fake_run

    def tearDown(self):
        cm.hbsim.run = self.real
        self.tmp.cleanup()

    def fake_run(self, mdir, script, out, packs=()):
        self.scripts.append(Path(script).read_text())
        sound = [0] * int(44.1 * 1000) + bursts(16, every=self.every)
        with wave.open(str(out / "sim.wav"), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(struct.pack(f"<{2 * len(sound)}h", *[v for s in sound for v in (s, s)]))
        (out / "sim-leds.txt").write_text("1000 PLAY 1\n")
        stats = {"phases": [{"name": "lead", "start_ms": 0, "end_ms": 1000},
                            {"name": "steps", "start_ms": 1000, "end_ms": 1000 + int(len(sound) / 44.1) - 1000}]}
        (out / "sim.json").write_text(json.dumps(stats))
        return {"ran": True, "rc": 0, "wav": out / "sim.wav", "stats": stats, "log": "-"}

    def checks(self, *items, every=STEP):
        self.every = every
        rep = cm.Report("t", self.out)
        cm.check_measures(self.out, self.out, rep, list(items), {})
        return {c["check"]: c for c in rep.d["checks"]}

    def test_in_time_passes_and_late_fails(self):
        self.assertTrue(self.checks(criterion())["accept: steps"]["ok"])
        c = self.checks(criterion(), every=130e-3 * R)["accept: steps"]
        self.assertFalse(c["ok"])
        self.assertIn("130 ms", c["why"])
        self.assertIn("the spec's 120.0 ±0.5", c["why"])

    def test_one_run_per_script(self):
        cs = self.checks(criterion(), criterion(what="lit", measure="led_state", led="PLAY", want=1, tol=0),
                         criterion(what="count", measure="onset_count", want=None, tol=None, min=16, max=16),
                         criterion(what="other script", script="0 phase steps\n2000 end\n", measure="peak_dbfs",
                                   want=None, tol=None, max=0))
        self.assertEqual(len(self.scripts), 2)
        self.assertTrue(all(c["ok"] for c in cs.values()), cs)
        self.assertEqual(cs["accept: count"]["measured"], 16)

    def test_a_missing_phase_fails(self):
        c = self.checks(criterion(phase="nowhere", script="0 phase nowhere\n10 end\n"))["accept: steps"]
        self.assertFalse(c["ok"])
        self.assertIn("no phase nowhere", c["why"])


if __name__ == "__main__":
    unittest.main()
