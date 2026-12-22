# SPDX-License-Identifier: GPL-3.0-only
"""Milestones: an approved spec lists its rounds in order and one budget; after agent-ready the factory builds each
milestone onto the same pull request without a new approval, while the check is green, the review has no must-fix
open, no review round is under way and the budget holds a plan and a build. It stops and says why after a listen
milestone, before one that redefines an earlier target and while a must-fix is open; an operator's next-milestone
(after that comment) lets it go on. A spent budget no label lifts. The one approval is bound to the whole spec's
SHA-256. Deterministic: the fakes of fakes.py, no agent, no money.

  python3 -m unittest discover -s tests/factory -v"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from fakes import GOOD, MAINTAINER, SPEC_TOML, args, builder_writes, factory  # noqa: E402

F = factory.FACTORY_REPO
MALLORY = "mallory"
MILESTONES = """
[[milestones]]
name = "voice"
what = "the sine, played over MIDI"

[[milestones]]
name = "panel"
what = "the panel's LEDs"
listen = true

[[milestones]]
name = "song"
what = "a song mode"

[[accept]]
kind = "level"
what = "level at velocity 127"
note = 60
peak_dbfs = -12.0
db = 3
milestone = "panel"
"""
SPEC_M = SPEC_TOML + MILESTONES
STEP = {2: dict(GOOD, **{"modules/tiny/panel.c": "/* SPDX-License-Identifier: GPL-3.0-only */\nint leds = 16;\n"}),
        3: dict(GOOD, **{"modules/tiny/panel.c": "/* SPDX-License-Identifier: GPL-3.0-only */\nint leds = 16;\n",
                         "modules/tiny/song.c": "/* SPDX-License-Identifier: GPL-3.0-only */\nint songs = 4;\n"})}


def finding(i, severity, text):
    return {"id": i, "where": "modules/tiny/tiny.c:2", "severity": severity, "text": text}


def reviews(*findings):
    return lambda box, p: ({"result": json.dumps({"checked": "check_module.py: ready", "findings": list(findings)}),
                            "total_cost_usd": 0.4}, "ok")


class Base(unittest.TestCase):
    def setUp(self):
        self.w = fakes.World()
        factory.update_status(open=True, since="earlier")
        self.prompts = {}

    def start(self, spec=SPEC_M, **limits):
        if limits:
            self.w.operators([MAINTAINER], **limits)
        self.w.request(spec=spec)
        self.w.agents["builder"] = builder_writes(GOOD)
        factory.do_builder(7, args())
        (self.n,) = list(self.w.factory_prs())

    def roles(self):
        return [c["role"] for c in self.w.agent_calls]

    def issue_comments(self, mark=""):
        return [c["body"] for c in self.w.dock_issue(7)["comments"] if mark in c["body"]]

    def due(self):
        return factory.find_builder({"open_agent_prs": len([p for p in self.w.factory_prs().values()
                                                             if p["state"] == "OPEN"])})

    def green_and_reviewed(self, *findings):
        """CI on the pull request's head, then its review"""
        self.assertEqual(self.w.ci(F, self.w.factory_prs()[self.n]["head"]), "success")
        self.w.agents["reviewer"] = reviews(*findings)
        (item,) = factory.find_reviewer({})
        factory.do_reviewer(item, args())

    def next(self, m, files=None):
        """the next tick's builder: milestone m (writing files, else STEP[m])"""
        def planner(box, prompt):
            self.prompts["planner"] = prompt
            return {"result": f"# Plan: TINY milestone {m}\n", "total_cost_usd": 0.2}, "ok"

        def builder(box, prompt):
            self.prompts["builder"] = prompt
            self.prompts["spec"] = (box / "modules/tiny/spec.toml").read_text()
            return builder_writes(files or STEP[m])(box, prompt)
        self.w.agents.update(planner=planner, builder=builder)
        self.assertEqual(self.due(), [7])
        factory.do_builder(7, args())

    def spec_on_branch(self):
        return self.w.show(F, self.w.factory_prs()[self.n]["head"], "modules/tiny/spec.toml")


class Roadmap(Base):
    def test_the_milestones_are_built_under_one_approval_until_a_listen_stop(self):
        self.start()
        self.assertIn("# milestone: 1 of 3, voice\n", self.spec_on_branch())
        self.assertIn("Factory-Milestone: 1 of 3", fakes.run("git", "-C", self.w.bare[F], "log", "-1", "--format=%B",
                                                              self.w.head(F, "agent/tiny")))
        pr = self.w.factory_prs()[self.n]
        self.assertIn("| Milestone | 1 of 3, voice: the sine, played over MIDI; next panel, by itself", pr["body"])
        self.assertEqual(self.due(), [])                        # no CI yet
        self.w.ci(F, "agent/tiny")
        self.assertEqual(self.due(), [])                        # no review yet
        self.w.agents["reviewer"] = reviews()
        (item,) = factory.find_reviewer({})
        factory.do_reviewer(item, args())
        self.next(2)                                            # no new approval: agent-ready from the start holds
        self.assertIn("milestone 2 of 3 (panel)", self.prompts["planner"])
        self.assertIn("2. panel: the panel's LEDs (THIS ONE)", self.prompts["builder"])
        self.assertIn("3. song: a song mode (later)", self.prompts["builder"])
        self.assertIn("as milestone 1 (voice) left it", self.prompts["builder"])
        self.assertIn("# milestone: 2 of 3, panel\n", self.prompts["spec"])
        self.assertEqual(list(self.w.factory_prs()), [self.n])  # the same pull request
        self.assertIn("int leds", self.w.show(F, "agent/tiny", "modules/tiny/panel.c"))
        self.assertTrue(any(c["body"].startswith(factory.MILESTONE_BUILT_MARK.format(self.n, 1, 2)) and
                            "## Milestone 2 of 3 (panel)" in c["body"] for c in pr["comments"]))
        self.assertIn("after the maintainer listens", pr["body"])
        self.assertEqual(self.roles(), ["planner", "builder", "reviewer", "planner", "builder"])

        self.green_and_reviewed()
        self.assertEqual(self.due(), [7])                       # the listen stop, to be said
        factory.do_builder(7, args())
        (hold,) = self.issue_comments("The factory stopped")
        self.assertIn("before milestone 3 of 3 (song): a song mode", hold)
        self.assertIn("milestone 2 (panel) is a listen stop", hold)
        self.assertIn("`next-milestone`", hold)
        self.assertEqual(self.due(), [])                        # said: nothing until an operator answers
        factory.do_builder(7, args())
        self.assertEqual(len(self.issue_comments("The factory stopped")), 1)
        self.assertEqual(self.roles().count("builder"), 2)

        self.w.label(7, "next-milestone", MALLORY)              # not an operator: nothing
        self.assertEqual(self.due(), [])
        self.w.label(7, "next-milestone", MAINTAINER)
        self.next(3)
        self.assertIn("# milestone: 3 of 3, song\n", self.spec_on_branch())
        self.assertNotIn("next-milestone", self.w.dock_issue(7)["labels"])     # used
        self.assertIn("the last: the maintainer listens and merges", self.w.factory_prs()[self.n]["body"])
        self.green_and_reviewed()
        self.assertEqual(self.due(), [])                        # all built
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 3)

    def test_a_label_from_before_the_stop_does_not_lift_it(self):
        self.start()
        self.w.label(7, "next-milestone", MAINTAINER)           # early: before anything was said
        self.green_and_reviewed()
        self.next(2)
        self.green_and_reviewed()
        factory.do_builder(7, args())                           # the listen stop
        self.assertEqual(len(self.issue_comments("The factory stopped")), 1)
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 2)

    def test_a_red_check_waits_for_the_fixer(self):
        self.start()
        self.green_and_reviewed()
        self.w.ci(F, "agent/tiny", conclusion="failure")       # run again on the same commit: red now
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 1)

    def test_needs_human_on_the_pull_request_holds_everything(self):
        self.start()
        self.green_and_reviewed()
        self.w.factory_prs()[self.n]["labels"].add("needs-human")
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 1)

    def test_an_edited_spec_lapses_the_whole_roadmap(self):
        self.start()
        self.green_and_reviewed()
        self.w.advance(minutes=2)
        self.w.dock_issue(7)["comments"][0]["updated_at"] = self.w.iso()   # the spec comment, after agent-ready
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 1)


class Review(Base):
    def test_each_milestone_has_its_own_review_round(self):
        self.start()
        self.green_and_reviewed(finding("f1", "should_fix", "The level is a little low."))
        self.assertEqual(self.due(), [])                        # the review round first
        self.w.agents["fixer"] = builder_writes(dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: "
                                                              "GPL-3.0-only */\nint tiny(void) { return 441; }\n"}))
        factory.do_fixer(self.n, args())
        self.assertIn("review-fix", self.w.factory_prs()[self.n]["labels"])
        self.green_and_reviewed()
        self.next(2)
        self.assertNotIn("review-fix", self.w.factory_prs()[self.n]["labels"])   # milestone 2's to use
        self.green_and_reviewed(finding("f2", "must_fix", "The LEDs stay dark."))
        self.assertEqual(factory.find_fixer({"agent_prs": factory.agent_prs()}), [self.n])

    def test_a_must_fix_the_round_did_not_close_stops_and_asks(self):
        self.start()
        self.green_and_reviewed(finding("f1", "must_fix", "A division by zero at velocity 0."))
        self.w.agents["fixer"] = builder_writes(dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: "
                                                              "GPL-3.0-only */\nint tiny(void) { return 442; }\n"}))
        factory.do_fixer(self.n, args())
        self.green_and_reviewed(finding("f3", "must_fix", "Still a division by zero."))
        self.assertEqual(self.due(), [])                        # the second round first, nothing said
        factory.do_builder(7, args())
        self.assertEqual(self.issue_comments("The factory stopped"), [])
        self.w.agents["fixer"] = builder_writes(dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: "
                                                              "GPL-3.0-only */\nint tiny(void) { return 443; }\n"}))
        factory.do_fixer(self.n, args())
        self.assertIn("review-fix-2", self.w.factory_prs()[self.n]["labels"])
        self.green_and_reviewed(finding("f4", "must_fix", "Still a division by zero, elsewhere."),
                                finding("f5", "should_fix", "The card says 440 Hz."))
        self.assertEqual(self.roles().count("fixer"), 2)
        self.assertEqual(self.due(), [7])                       # both rounds used: the stop
        factory.do_builder(7, args())
        (hold,) = self.issue_comments("The factory stopped")
        self.assertIn("must-fix findings open: `f4`", hold)
        self.assertEqual(self.roles().count("builder"), 1)
        self.w.label(7, "next-milestone", MAINTAINER)           # the maintainer's call: go on anyway
        self.next(2)
        self.assertEqual(self.roles().count("builder"), 2)
        self.assertIn("<left open>", self.prompts["builder"])  # the next milestone's builder gets what is open
        self.assertIn("[f4] modules/tiny/tiny.c:2 (must fix): Still a division by zero, elsewhere.",
                      self.prompts["builder"])
        self.assertIn("[f5]", self.prompts["builder"])
        self.assertNotIn("left open", self.prompts["planner"])

    def test_should_fix_left_after_a_clean_round_goes_to_the_next_builder(self):
        self.start()
        self.green_and_reviewed(finding("f1", "should_fix", "The level is a little low."))
        self.w.agents["fixer"] = builder_writes(dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: "
                                                              "GPL-3.0-only */\nint tiny(void) { return 441; }\n"}))
        factory.do_fixer(self.n, args())
        self.green_and_reviewed(finding("f2", "should_fix", "The card is a little long."))
        self.assertEqual(factory.find_fixer({"agent_prs": factory.agent_prs()}), [])   # no must fix: no 2nd round
        self.next(2)                                            # no stop either: a should fix holds nothing
        self.assertIn("[f2] modules/tiny/tiny.c:2 (should fix): The card is a little long.", self.prompts["builder"])
        self.assertEqual(self.roles().count("fixer"), 1)


class Budget(Base):
    def test_a_spent_budget_stops_and_no_label_lifts_it(self):
        self.start(job_budget_usd=20)                           # $20 for the whole spec
        self.green_and_reviewed()
        self.assertEqual(self.due(), [7])
        factory.do_builder(7, args())
        (hold,) = self.issue_comments("The factory stopped")
        self.assertIn("the spec's budget is spent", hold)
        self.assertIn("No label lifts this", hold)
        self.w.label(7, "next-milestone", MAINTAINER)
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 1)

    def test_lower_run_caps_let_the_budget_reach_further(self):
        self.start(spec=SPEC_M + "\n[budget]\nusd = 20\nbuilder_run = 8\nplanner_run = 2\n")
        self.green_and_reviewed()
        self.next(2)
        self.assertEqual(self.roles().count("builder"), 2)

    def test_the_spec_budget_spans_its_milestones(self):
        self.start()
        self.green_and_reviewed()
        self.next(2)
        key = f"{F}#7:build:{factory.sha(SPEC_M.strip() + chr(10))[:12]}"
        spent = factory.grant_spent(key)
        self.assertAlmostEqual(spent, 0.2 + 1.5 + 0.4 + 0.2 + 1.5, places=2)    # both milestones and the review


class Targets(Base):
    def test_a_milestone_that_redefines_an_earlier_target_stops_first(self):
        spec = SPEC_TOML + MILESTONES.replace('listen = true\n', '') + """
[[accept]]
kind = "level"
what = "level at velocity 127"
note = 60
peak_dbfs = -6.0
db = 3
milestone = "song"
"""
        self.start(spec=spec)
        self.green_and_reviewed()
        self.next(2)                                            # panel: no listen here, nothing redefined
        self.green_and_reviewed()
        self.assertEqual(self.due(), [7])
        factory.do_builder(7, args())
        (hold,) = self.issue_comments("The factory stopped")
        self.assertIn("milestone 3 (song) changes `level at velocity 127`, a target of milestone panel", hold)
        self.w.label(7, "next-milestone", MAINTAINER)
        self.next(3)
        self.assertEqual(self.roles().count("builder"), 3)


class Shape(Base):
    def test_every_label_fits_github(self):
        for name, (color, text) in factory.LABELS.items():
            self.assertLessEqual(len(text), 100, name)          # GitHub refuses a longer description (HTTP 422)
            self.assertLessEqual(len(name), 50, name)
            self.assertRegex(color, r"^[0-9a-f]{6}$", name)

    def test_malformed_milestones_stop_before_any_agent(self):
        self.w.request(spec=SPEC_TOML + '\n[[milestones]]\nname = "Voice One"\nwhat = "x"\n')
        self.assertEqual(self.due(), [7])                       # so the tick says why
        factory.do_builder(7, args())
        self.assertEqual(self.roles(), [])
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])
        self.assertIn("the spec's milestones: [[milestones]] 1: name", self.issue_comments()[-1])

    def test_triage_marks_a_draft_whose_milestones_cannot_be_built(self):
        self.w.request(spec=SPEC_TOML, approve=False)
        self.w.dock_issue(7)["comments"].clear()
        bad = SPEC_M.replace('name = "song"', 'name = "panel"')
        self.w.agents["triage"] = lambda box, p: ({"result": f"## Draft spec: TINY\n\n```toml\n{bad}```\n",
                                                   "total_cost_usd": 0.3}, "ok")
        factory.do_triage(7, args())
        (draft,) = self.issue_comments(factory.SPEC_MARK)
        self.assertIn("The factory's check of this draft:** [[milestones]]: each name once", draft)

    def test_a_criterion_naming_no_listed_milestone_stops(self):
        self.w.request(spec=SPEC_TOML + MILESTONES.replace('milestone = "panel"', 'milestone = "pannel"'))
        factory.do_builder(7, args())
        self.assertEqual(self.roles(), [])
        self.assertIn("'pannel' is not one of voice, panel, song", self.issue_comments()[-1])

    def test_a_spec_without_milestones_is_built_once_as_before(self):
        self.start(spec=SPEC_TOML)
        self.assertNotIn("# milestone", self.spec_on_branch())
        self.assertNotIn("| Milestone |", self.w.factory_prs()[self.n]["body"])
        self.green_and_reviewed()
        self.assertEqual(self.due(), [])
        factory.do_builder(7, args())
        self.assertEqual(self.roles().count("builder"), 1)

    def test_no_record_of_this_spec_here_builds_nothing_again(self):
        self.start()
        self.green_and_reviewed()
        for f in (factory.HOME / "jobs").glob("build-7*.json"):
            f.unlink()                                          # this Mac's records lost: not a reason to pay again
        self.assertEqual(self.due(), [])

    def test_after_a_merge_at_the_listen_stop_the_next_milestone_has_its_own_branch(self):
        self.start()
        self.green_and_reviewed()
        self.next(2)
        self.green_and_reviewed()
        factory.do_builder(7, args())                           # the listen stop
        self.w.merge(F, self.n)
        self.w.label(7, "next-milestone", MAINTAINER)
        self.next(3, dict(STEP[3], **{"modules/tiny/module.cfg": "name = TINY\nversion = 2\n"}))
        (new,) = [p for p in self.w.factory_prs().values() if p["number"] != self.n]
        self.assertEqual(new["head"], "agent/tiny-m3")
        self.assertIn("milestone 3 of 3 (song)", new["title"])
        self.assertIn("milestone 2 (panel) is merged, so raise `version`", self.prompts["builder"])


if __name__ == "__main__":
    unittest.main()
