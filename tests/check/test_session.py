# SPDX-License-Identifier: GPL-3.0-only
"""tools/check_module.py's [session]: the notes the standard tests play, named in the approved spec, for a module
whose notes are not a keyboard's (a drum machine on the GM map). It changes the notes, never the checks: without
one the session is the standard one, line for line; with one every phase, time and threshold stays. Needs FM1_DOCK
(the check imports fm1-dock's tools).

  python3 -m unittest discover -s tests/check -v"""
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import check_module as cm  # noqa: E402

DRUMS = {"note": 36, "chord": [36, 38, 39, 42], "key": 1, "why": "GM drums"}


def events(script):
    """[(ms, what, rest)] of a harness script, comments left out"""
    return [(int(f[0]), f[1], f[2:]) for f in (x.split() for x in script.splitlines()) if f and f[0] != "#"]


def phase_of(script):
    """{phase: [(ms, what, rest)]}"""
    out, now = {}, None
    for ms, what, rest in events(script):
        if what == "phase":
            now = rest[0]
        out.setdefault(now, []).append((ms, what, rest))
    return out


class Problem(unittest.TestCase):
    def test_good_and_none(self):
        self.assertIsNone(cm.session_problem({}))
        self.assertIsNone(cm.session_problem({"session": DRUMS}))
        self.assertIsNone(cm.session_problem({"session": {"key": 0}}))

    def test_what_is_wrong(self):
        bad = {
            "note": (128, "note: a MIDI note"), "chord": ([36, 36], "chord: 1 to 8 different"),
            "key": (27, "key: a panel key"), "why": (3, "why: text"),
        }
        for k, (v, why) in bad.items():
            self.assertIn(why, cm.session_problem({"session": dict(DRUMS, **{k: v})}), k)
        self.assertIn("chord: 1 to 8", cm.session_problem({"session": {"chord": list(range(40, 49))}}))
        self.assertIn("chord: 1 to 8", cm.session_problem({"session": {"chord": []}}))
        self.assertIn("note: a MIDI note", cm.session_problem({"session": {"note": True}}))
        self.assertIn("note, chord or key", cm.session_problem({"session": {"why": "x"}}))

    def test_it_cannot_skip_a_check(self):
        """config/sessions.json's sim = "safety", play and packs are fm1-dock's modules' own: a spec has none"""
        for k, v in (("sim", "safety"), ("play", "1500:26"), ("packs", ["x"]), ("delay_ms", 900)):
            self.assertIn("only", cm.session_problem({"session": dict(DRUMS, **{k: v})}), k)

    def test_a_bad_session_fails_the_spec(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec.toml").write_text('[session]\nnote = 200\n')
            rep = cm.Report("t", Path(d))
            cm.read_spec(Path(d), rep)
        (c,) = [c for c in rep.d["checks"] if c["check"] == "spec"]
        self.assertFalse(c["ok"])
        self.assertIn("note: a MIDI note", c["why"])
        self.assertEqual(cm.spec_session({"session": {"note": 200}}), {})


class Standard(unittest.TestCase):
    """without a [session], or with an empty part of one, the session is the standard one"""
    def test_the_defaults_are_the_standard_session(self):
        self.assertEqual(cm.play_for({}), cm.PLAY)
        self.assertEqual(cm.behaviour_for({}).split("\n", 1)[1], cm.hbsim.SCRIPT.read_text())

    def test_no_session_is_no_session(self):
        self.assertEqual(cm.spec_session({}), {})
        self.assertEqual(cm.spec_session(None), {})


class Drums(unittest.TestCase):
    def setUp(self):
        self.std = phase_of(cm.hbsim.SCRIPT.read_text())
        self.new = phase_of(cm.behaviour_for(DRUMS))

    def test_every_phase_and_its_time_stays(self):
        self.assertEqual(list(self.new), list(self.std))
        for p in self.std:
            first = lambda xs: [x for x in xs if x[1] == "phase"]
            self.assertEqual(first(self.new[p]), first(self.std[p]), p)
            self.assertEqual(self.new[p][-1][0] if p != "chord8" else 0, self.std[p][-1][0] if p != "chord8" else 0)
        self.assertEqual(events(cm.behaviour_for(DRUMS))[-1], events(cm.hbsim.SCRIPT.read_text())[-1])   # the end

    def test_the_note_and_the_sustained_note(self):
        for p in ("note", "sustain"):
            notes = {r[0] for _, w, r in self.new[p] if w in ("on", "off")}
            self.assertEqual(notes, {"36"}, p)
        self.assertIn((8500, "cc", ["64", "127"]), self.new["sustain"])        # the pedal still goes down first

    def test_the_chord(self):
        ons = [(ms, r[0]) for ms, w, r in self.new["chord8"] if w == "on"]
        self.assertEqual(ons, [(14000, "36"), (14010, "38"), (14020, "39"), (14030, "42")])
        self.assertIn((16000, "cc", ["123", "0"]), self.new["all_off"] + self.new["chord8"])

    def test_stealing_is_the_standard_sixteen(self):
        self.assertEqual(self.new["steal"], self.std["steal"])
        self.assertEqual(self.new["steal_release"], self.std["steal_release"])

    def test_fm1_emu_plays_the_key_note_and_chord(self):
        play = cm.play_for(DRUMS).split(",")
        self.assertEqual(play[:4], ["1500:15@100", "2300:15^", "2600:m902464", "3400:m802400"])
        self.assertEqual(play[4:8], ["3800:m902464", "3810:m902664", "3820:m902764", "3830:m902a64"])
        for t0, t1 in cm.WINDOWS.values():                    # each window still has its event before it starts
            self.assertTrue(any(t0 * 1000 - 800 <= int(e.split(":")[0]) <= t0 * 1000 for e in play), (t0, t1))

    def test_spec_session(self):
        s = cm.spec_session(tomllib.loads('[session]\nnote = 36\nchord = [36, 38, 39, 42]\nkey = 1\nwhy = "GM"\n'))
        self.assertEqual(s["play"], cm.play_for(DRUMS))
        self.assertEqual(s["behaviour"], cm.behaviour_for(DRUMS))
        self.assertEqual(s["why"], "the spec's [session] (note 36, chord 36 38 39 42, panel key 1): GM")
        self.assertNotIn("sim", s)                            # never the safety-only session


class Used(unittest.TestCase):
    """check_sim runs the spec's notes; a module of fm1-dock's own keeps config/sessions.json's"""
    def test_check_sim_runs_the_session_script(self):
        seen, real = [], cm.hbsim.run

        def fake(mdir, script=cm.hbsim.SCRIPT, out=None, packs=()):
            seen.append(Path(script).read_text())
            return {"built": False, "log": "-"}
        cm.hbsim.run = fake
        try:
            with tempfile.TemporaryDirectory() as d:
                cm.check_sim(Path(d), Path(d), cm.Report("t", Path(d)), cm.spec_session({"session": DRUMS}))
                cm.check_sim(Path(d), Path(d), cm.Report("t", Path(d)), {})
        finally:
            cm.hbsim.run = real
        self.assertIn("3500 on 36 100", seen[0])
        self.assertEqual(seen[1], cm.hbsim.SCRIPT.read_text())

    def test_note_names(self):
        self.assertEqual([cm.note_name(n) for n in (60, 36, 42, 0)], ["C4", "C2", "F#2", "C-1"])


if __name__ == "__main__":
    unittest.main()
