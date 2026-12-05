# SPDX-License-Identifier: GPL-3.0-only
"""The planner: between the operator's approval and the builder, under the same approval and the same request
budget. Its plan is committed beside the spec as modules/<dir>/PLAN.md, posted on the request, and given to the
builder; a failed attempt's notes reach the next one. Deterministic: the fakes of fakes.py, no agent, no money.

  python3 -m unittest discover -s tests/factory -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from fakes import GOOD, MAINTAINER, PLAN, args, builder_writes, factory  # noqa: E402

F = factory.FACTORY_REPO
KEY = "ghp_" + "A1b2C3d4" * 5


class Base(unittest.TestCase):
    def setUp(self):
        self.w = fakes.World()
        factory.update_status(open=True, since="earlier")

    def build(self, n=7):
        factory.do_builder(n, args())

    def roles(self):
        return [c["role"] for c in self.w.agent_calls]

    def plans_posted(self):
        return [c["body"] for c in self.w.dock_issue(7)["comments"] if "factory:plan" in c["body"]]

    def starts(self, role):
        return [r for r in factory.ledger_rows() if r.get("phase") == "start" and r["role"] == role]


class Plan(Base):
    def test_the_plan_reaches_the_builder_the_branch_and_the_request(self):
        self.w.request()
        seen = {}

        def planner(box, prompt):
            seen["claude_md"] = (box / "CLAUDE.md").read_text()      # an export of main
            seen["spec"] = "<spec>" in prompt and "TINY" in prompt
            return {"result": PLAN, "total_cost_usd": 0.4}, "ok"

        def builder(box, prompt):
            seen["prompt_plan"] = f"<plan>\n{PLAN}" in prompt
            seen["file_plan"] = (box / "modules/tiny/PLAN.md").read_text()
            return builder_writes(GOOD)(box, prompt)
        self.w.agents.update(planner=planner, builder=builder)
        self.build()
        self.assertEqual(self.roles(), ["planner", "builder"])
        self.assertEqual(seen["claude_md"], "rules\n")
        self.assertTrue(seen["spec"])
        self.assertTrue(seen["prompt_plan"])
        self.assertEqual(seen["file_plan"], PLAN)
        self.assertEqual(self.w.show(F, "agent/tiny", "modules/tiny/PLAN.md"), PLAN)
        posted = self.plans_posted()
        self.assertEqual(len(posted), 1)
        self.assertIn(PLAN.strip(), posted[0])
        planner_call = self.w.agent_calls[0]
        self.assertEqual([t for t in planner_call["tools"] if not t.startswith(("Read", "Grep", "Glob"))], [])
        self.assertEqual(self.starts("planner")[0]["grant"], self.starts("builder")[0]["grant"])   # one approval
        self.assertEqual(self.starts("planner")[0]["cap_usd"], factory.BUDGET_USD["planner"])
        self.build()                                                  # done: no new plan, no new comment
        self.assertEqual(self.roles(), ["planner", "builder"])
        self.assertEqual(len(self.plans_posted()), 1)

    def test_no_plan_without_approval(self):
        self.w.request(approve=False)
        self.build()
        self.w.request(approver="mallory")
        self.build()
        self.assertEqual(self.roles(), [])

    def test_approval_withdrawn_just_before_the_planner(self):
        self.w.request()
        export = factory.export

        def withdraw_then_export(repo_dir, sha, dest):
            if dest.name.startswith("plan-"):
                self.w.label(7, "agent-ready", MAINTAINER, remove=True)
            return export(repo_dir, sha, dest)
        factory.export = withdraw_then_export
        try:
            self.build()
        finally:
            factory.export = export
        self.assertEqual(self.roles(), [])
        self.assertTrue(any(r.get("phase") == "denied" and r["role"] == "planner" for r in factory.ledger_rows()))
        self.assertIsNone(self.w.head(F, "agent/tiny"))

    def test_a_plan_with_a_credential_is_held_back(self):
        self.w.request()
        self.w.agents["planner"] = lambda box, p: ({"result": f"# Plan: TINY\nuse {KEY}", "total_cost_usd": 0.4}, "ok")
        self.build()
        self.assertEqual(self.roles(), ["planner"])
        self.assertEqual(self.plans_posted(), [])
        self.assertFalse(any(KEY in c["body"] for c in self.w.dock_issue(7)["comments"]))
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])
        self.assertIsNone(self.w.head(F, "agent/tiny"))

    def test_a_failed_plan_is_tried_again_then_stops(self):
        self.w.request()
        self.w.agents["planner"] = lambda box, p: ({"result": "I could not read the base.", "total_cost_usd": 0.4}, "ok")
        self.build()
        self.assertNotIn("needs-human", self.w.dock_issue(7)["labels"])
        self.build()
        self.build()
        self.assertEqual(self.roles(), ["planner"] * factory.PLAN_TRIES)    # never the builder without a plan
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])

    def test_the_plan_counts_against_the_request_budget(self):
        self.w.operators([MAINTAINER], job_budget_usd=26)
        self.w.request()
        self.w.agents["planner"] = lambda box, p: ({"result": PLAN, "total_cost_usd": 2.5}, "ok")
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(self.starts("builder")[0]["cap_usd"], 23.5)       # 26 - 2.5, under the builder's 25

    def test_the_days_ceiling_holds_for_the_planner(self):
        factory.ledger({"phase": "end", "run": "a", "role": "builder", "item": "x", "cost_usd": factory.DAILY_USD - 2})
        self.w.request()
        self.build()
        self.assertEqual(self.roles(), [])                            # $2 left < the planner's $3
        self.assertIn("ceiling", factory.read_status()["problem"])
        self.assertNotIn("needs-human", self.w.dock_issue(7)["labels"])   # tomorrow it goes on

    def test_a_crash_after_planning_does_not_plan_again(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.w.fail_when(lambda a: a == ("claude", "builder"))
        with self.assertRaises(fakes.Injected):
            self.build()
        self.build()
        self.assertEqual(self.roles(), ["planner", "builder"])
        self.assertEqual(len(self.plans_posted()), 1)
        self.assertTrue(self.w.head(F, "agent/tiny"))

    def test_a_new_spec_gets_a_new_plan(self):
        self.w.request()
        job = factory.Job("build-7")
        job.set(spec="0" * 64, plan="# Plan: an older spec's", plan_spec="0" * 64, plan_tries=2)
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(self.roles(), ["planner", "builder"])
        self.assertEqual(self.w.show(F, "agent/tiny", "modules/tiny/PLAN.md"), PLAN)


class Attempts(Base):
    def test_the_second_attempt_starts_from_the_first(self):
        self.w.request()
        prompts = []

        def builder(box, prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                (box / "build").mkdir(exist_ok=True)
                (box / "build/progress.md").write_text(f"Step 3: the filter is unstable at resonance 127. {KEY}\n")
                return {"result": "", "is_error": True, "subtype": "error_max_budget_usd"}, "ok"
            return builder_writes(GOOD)(box, prompt)
        self.w.agents["builder"] = builder
        self.build()
        self.build()
        self.assertNotIn("<previous attempt>\nAttempt", prompts[0])
        self.assertIn("<previous attempt>\nAttempt 1 ended: budget.", prompts[1])
        self.assertIn("the filter is unstable at resonance 127", prompts[1])
        self.assertNotIn(KEY, prompts[1])
        self.assertEqual(self.roles(), ["planner", "builder", "builder"])     # one plan for both
        self.assertTrue(self.w.head(F, "agent/tiny"))

    def test_the_plan_is_not_the_agents_to_change(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(dict(GOOD, **{"modules/tiny/PLAN.md": "# Plan: mine now\n"}))
        self.build()
        self.assertIsNone(self.w.head(F, "agent/tiny"))
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])
        self.assertIn("PLAN.md", self.w.dock_issue(7)["comments"][-1]["body"])


if __name__ == "__main__":
    unittest.main()
