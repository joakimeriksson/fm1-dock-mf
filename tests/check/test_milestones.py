# SPDX-License-Identifier: GPL-3.0-only
"""tools/milestones.py and the check's use of it: a spec's [[milestones]], the milestone spec.toml's header names, the
[[accept]] criteria due by then, and a later milestone that redefines an earlier target. The check part needs
FM1_DOCK (the check imports fm1-dock's tools).

  python3 -m unittest discover -s tests/check -v"""
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import milestones as ms  # noqa: E402

SPEC = """[module]
name = "KIT"
dir = "kit"

[[milestones]]
name = "voices"
what = "kick, snare, clap and hats over MIDI"

[[milestones]]
name = "steps"
what = "the step sequencer on the panel"
listen = true

[[accept]]
kind = "pitch"
what = "kick tuning"
note = 36
hz = 55.0

[[accept]]
kind = "measure"
what = "16ths at 120 BPM"
milestone = "steps"
measure = "onset_interval_ms"
phase = "steps"
want = 125.0
tol = 1.0
script = "0 phase steps\\n2000 end\\n"
"""


def spec(text=SPEC):
    return tomllib.loads(text)


class Shape(unittest.TestCase):
    def test_a_good_spec(self):
        self.assertIsNone(ms.problem(spec()))
        self.assertEqual([m["name"] for m in ms.listed(spec())], ["voices", "steps"])

    def test_no_milestones_is_fine(self):
        self.assertIsNone(ms.problem(spec(SPEC.split("[[milestones]]")[0])))

    def test_what_is_wrong(self):
        bad = {
            'name = "voices"': ('name = "Voices"', "name: lowercase"),
            'listen = true': ('listen = "yes"', "listen: true or false"),
            'milestone = "steps"': ('milestone = "sequencer"', "'sequencer' is not one of voices, steps"),
            'what = "the step sequencer on the panel"': ('what = ""', "what: what this milestone builds"),
        }
        for old, (new, why) in bad.items():
            self.assertIn(why, ms.problem(spec(SPEC.replace(old, new, 1))), new)
        self.assertIn("each name once", ms.problem(spec(SPEC.replace('name = "steps"', 'name = "voices"'))))
        self.assertIn("name, what and listen only", ms.problem(spec(SPEC.replace("listen = true", "usd = 9"))))

    def test_a_criterion_naming_a_milestone_needs_the_list(self):
        no_list = SPEC.split("[[milestones]]")[0] + SPEC[SPEC.index("[[accept]]"):]
        self.assertIn("1 criteria name a milestone", ms.problem(spec(no_list)))


class Header(unittest.TestCase):
    def test_the_header_names_the_milestone(self):
        s = spec()
        text = "# The spec the maintainer approved: x\n# sha256 of the TOML below: y\n" + ms.header(s, 1) + SPEC
        self.assertEqual(ms.header(s, 1), "# milestone: 1 of 2, voices\n")
        self.assertEqual(ms.now(s, text), 1)

    def test_no_header_is_the_last_milestone(self):
        self.assertEqual(ms.now(spec(), SPEC), 2)
        self.assertIsNone(ms.now(spec(SPEC.split("[[milestones]]")[0]), "x"))

    def test_a_header_that_does_not_fit_fails(self):
        for line in ("# milestone: 3 of 2, voices\n", "# milestone: 1 of 3, voices\n", "# milestone: 2 of 2, voices\n"):
            with self.assertRaises(ValueError):
                ms.now(spec(), line + SPEC)

    def test_a_line_inside_the_toml_is_not_the_header(self):
        self.assertEqual(ms.now(spec(), SPEC.replace("[[accept]]", "# milestone: 1 of 2, voices\n[[accept]]", 1)), 2)


class Due(unittest.TestCase):
    def test_criteria_are_due_from_their_milestone(self):
        s = spec()
        self.assertEqual([a["what"] for a in ms.due(s, 1)], ["kick tuning"])
        self.assertEqual([a["what"] for a in ms.due(s, 2)], ["kick tuning", "16ths at 120 BPM"])

    def test_without_milestones_all_are_due(self):
        s = spec(SPEC.split("[[milestones]]")[0] + SPEC[SPEC.index("[[accept]]"):].replace('milestone = "steps"\n', ""))
        self.assertEqual(len(ms.due(s, None)), 2)


class Changes(unittest.TestCase):
    def test_a_later_milestone_redefining_a_target_is_found(self):
        s = spec(SPEC + '\n[[accept]]\nkind = "pitch"\nwhat = "Kick tuning"\nnote = 36\nhz = 50.0\nmilestone = "steps"\n')
        self.assertEqual(ms.changes(s, 2), [("Kick tuning", "voices")])
        self.assertEqual(ms.changes(s, 1), [])

    def test_the_same_target_again_is_no_change(self):
        s = spec(SPEC + '\n[[accept]]\nkind = "pitch"\nwhat = "kick tuning"\nnote = 36\nhz = 55.0\nmilestone = "steps"\n')
        self.assertEqual(ms.changes(s, 2), [])


class Check(unittest.TestCase):
    """the check reads the header and says which milestone it holds the module to"""
    def test_read_spec_reports_the_milestone(self):
        import check_module as cm
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec.toml").write_text("# The spec\n" + ms.header(spec(), 1) + SPEC)
            rep = cm.Report("t", Path(d))
            s = cm.read_spec(Path(d), rep)
        self.assertEqual(s["_now"], 1)
        self.assertEqual(rep.d["milestone"], {"now": 1, "of": 2, "name": "voices", "later": ["16ths at 120 BPM"]})
        self.assertTrue(all(c["ok"] for c in rep.d["checks"]))

    def test_only_the_criteria_due_are_run(self):
        import check_module as cm
        runs, real = [], cm.hbsim.run

        def fake(mdir, script, out, packs=()):
            runs.append(Path(script).read_text())
            return {"ran": False, "rc": 1, "log": "-"}
        cm.hbsim.run = fake
        try:
            for k, want in ((1, 1), (2, 2)):
                runs.clear()
                with tempfile.TemporaryDirectory() as d:
                    (Path(d) / "spec.toml").write_text(ms.header(spec(), k) + SPEC)
                    rep = cm.Report("t", Path(d))
                    cm.check_acceptance(Path(d), Path(d), rep, cm.read_spec(Path(d), rep), {}, {})
                self.assertEqual(len(runs), want, k)            # the kick's note; then the steps' script too
        finally:
            cm.hbsim.run = real

    def test_a_bad_header_fails_the_spec(self):
        import check_module as cm
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec.toml").write_text("# milestone: 2 of 2, voices\n" + SPEC)
            rep = cm.Report("t", Path(d))
            cm.read_spec(Path(d), rep)
        (c,) = [c for c in rep.d["checks"] if c["check"] == "spec"]
        self.assertFalse(c["ok"])
        self.assertIn("header says milestone 2 of 2, voices", c["why"])


if __name__ == "__main__":
    unittest.main()
