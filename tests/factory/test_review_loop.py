# SPDX-License-Identifier: GPL-3.0-only
"""The review round: the reviewer may run the factory's own check and harness; its must-fix and should-fix findings
start a fixer round on the factory's own pull request, and its questions go first to the answerers as
clarification questions. A must fix still open after it starts one more (REVIEW_ROUNDS in all), and no more; the
operator's approval of the round is what pays for it, never the review itself. Deterministic: the fakes of
fakes.py, no agent, no money.

  python3 -m unittest discover -s tests/factory -v"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from fakes import GOOD, MAINTAINER, args, builder_writes, factory  # noqa: E402

F = factory.FACTORY_REPO
MALLORY = "mallory"
FIXED = dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: GPL-3.0-only */\n"
                                             "int tiny(void) { return 440; /* the review's f1 */ }\n"})


def finding(i, severity, text, where="modules/tiny/tiny.c:2", **q):
    return dict({"id": i, "where": where, "severity": severity, "text": text}, **q)


QUESTION = finding("gain", "question", "The gain departs from the plan: keep it?", why="the level target",
                   choices=[{"key": "A", "label": "keep it", "consequence": "louder"},
                            {"key": "B", "label": "the plan's", "consequence": "as planned"}], default="B")


def reviews(*findings, checked="check_module.py: ready; hbsim.py sim/notes.txt: 4 notes stop"):
    return lambda box, p: ({"result": json.dumps({"checked": checked, "findings": list(findings)}),
                            "total_cost_usd": 0.4}, "ok")


class Base(unittest.TestCase):
    def setUp(self):
        self.w = fakes.World()
        factory.update_status(open=True, since="earlier")
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        factory.do_builder(7, args())
        (self.n,) = list(self.w.factory_prs())
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")

    def review(self, fn):
        self.w.agents["reviewer"] = fn
        (item,) = factory.find_reviewer({})
        factory.do_reviewer(item, args())

    def fixer_due(self):
        return factory.find_fixer({"agent_prs": factory.agent_prs()})

    def comments(self, mark=""):
        return [c["body"] for c in self.w.factory_prs()[self.n]["comments"] if mark in c["body"]]

    def pr_labels(self):
        return self.w.factory_prs()[self.n]["labels"]

    def roles(self):
        return [c["role"] for c in self.w.agent_calls]


class Measures(Base):
    def test_the_reviewer_runs_the_trusted_check_and_edits_nothing(self):
        self.review(reviews())
        call = [c for c in self.w.agent_calls if c["role"] == "reviewer"][-1]
        tools = " ".join(call["tools"])
        self.assertIn(f"{factory.FACTORY}/tools/check_module.py:*", tools)
        self.assertIn(f"{factory.FACTORY}/tools/hbsim.py:*", tools)
        self.assertNotIn("Edit", tools)
        self.assertNotIn("Write", tools)
        box = call["dirs"][-1]                                  # the pull request's tree, beside main
        self.assertIn(f"check_module.py {box}/modules/tiny --out build/review/check", call["prompt"])
        self.assertIn(f"hbsim.py {box}/modules/tiny {box}/modules/tiny/sim/", call["prompt"])
        self.assertEqual(call["budget"], factory.BUDGET_USD["reviewer"])

    def test_the_posted_review_is_written_from_its_findings(self):
        self.review(reviews(finding("f1", "must_fix", "A division by zero at velocity 0."),
                            finding("f2", "should_fix", "@someone said the LED stays dark.")))
        (text,) = self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))
        self.assertIn("**Verdict:** findings to fix", text)
        self.assertIn("**Checked:** check_module.py: ready", text)
        self.assertIn("`modules/tiny/tiny.c:2` **must fix** `f1`: A division by zero", text)
        self.assertIn("@⁠someone", text)                     # names nobody
        self.assertIn("The review round starts", text)


class Round(Base):
    def test_findings_start_a_fixer_round_and_a_must_fix_left_one_more(self):
        self.review(reviews(finding("f1", "must_fix", "A division by zero at velocity 0."),
                            finding("f2", "should_fix", "The LED stays dark on the play page.")))
        self.assertEqual(self.fixer_due(), [self.n])
        before = self.w.head(F, "agent/tiny")

        def fixer(box, prompt):
            self.assertIn("<review>", prompt)
            self.assertIn("[f1] modules/tiny/tiny.c:2 (must fix): A division by zero", prompt)
            self.assertIn("[f2]", prompt)
            return builder_writes(FIXED, result="Fixed f1 and f2.")(box, prompt)
        self.w.agents["fixer"] = fixer
        factory.do_fixer(self.n, args())
        after = self.w.head(F, "agent/tiny")
        self.assertNotEqual(after, before)
        self.assertIn("review-fix", self.pr_labels())
        self.assertFalse(self.pr_labels() & {"fix-1", "fix-2", "needs-human"})    # CI's tries are untouched
        self.assertTrue(any("Review round 1 of 2: its fixer run" in t
                            for t in self.comments(factory.FIX_MARK.format(after))))
        self.assertEqual(self.fixer_due(), [])                  # CI has not run on the new commit
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")
        self.review(reviews(finding("f3", "must_fix", "Still a division by zero."), QUESTION))   # the new commit's
        (second,) = self.comments(factory.REVIEW_MARK.format(after))
        self.assertIn("Review round 2 of 2 starts", second)
        self.assertEqual(self.fixer_due(), [self.n])            # a must fix is still open: one more round

        def fixer2(box, prompt):
            self.assertIn("review round 2 of 2", prompt)
            self.assertIn("[f3]", prompt)
            again = dict(FIXED, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: GPL-3.0-only */\n"
                                                           "int tiny(void) { return 441; }\n"})
            return builder_writes(again, result="Fixed f3.")(box, prompt)
        self.w.agents["fixer"] = fixer2
        factory.do_fixer(self.n, args())                        # asks nothing: the question is the maintainer's
        self.assertEqual(self.comments("factory:questions rfix-"), [])
        self.assertEqual(self.roles().count("fixer"), 2)
        self.assertIn("review-fix-2", self.pr_labels())
        third = self.w.head(F, "agent/tiny")
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")
        self.assertTrue(any("Review round 2 of 2" in t for t in self.comments(factory.FIX_MARK.format(third))))
        self.review(reviews(finding("f4", "must_fix", "Still, again.")))
        (last,) = self.comments(factory.REVIEW_MARK.format(third))
        self.assertIn("2 review rounds are used", last)
        self.assertEqual(self.fixer_due(), [])                  # never a third
        factory.do_fixer(self.n, args())
        self.assertEqual(self.roles().count("fixer"), 2)

    def test_a_second_round_is_only_for_a_must_fix(self):
        self.review(reviews(finding("f1", "must_fix", "A division by zero at velocity 0.")))
        self.w.agents["fixer"] = builder_writes(FIXED, result="Fixed f1.")
        factory.do_fixer(self.n, args())
        after = self.w.head(F, "agent/tiny")
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")
        self.review(reviews(finding("f2", "should_fix", "The LED stays dark."), QUESTION))
        (text,) = self.comments(factory.REVIEW_MARK.format(after))
        self.assertIn("No must fix is left", text)
        self.assertEqual(self.fixer_due(), [])
        self.assertEqual(self.roles().count("fixer"), 1)

    def test_questions_wait_for_an_answerer_then_the_fixer_takes_the_answers(self):
        self.review(reviews(QUESTION))
        (text,) = self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))
        self.assertIn("**Verdict:** needs the maintainer's decision", text)
        self.assertEqual(self.fixer_due(), [self.n])
        factory.do_fixer(self.n, args())                        # asks; runs nothing
        (asked,) = self.comments("factory:questions rfix-")
        self.assertIn("**`gain`**", asked)
        self.assertIn("The reviewer asks", asked)
        self.assertNotIn("fixer", self.roles())
        self.assertIn("awaiting-input", self.w.dock_issue(7)["labels"])
        factory.do_fixer(self.n, args())
        self.w.advance(minutes=3)
        self.w.comment(F, self.n, MALLORY, "gain: A")           # not an answerer: no answer
        factory.do_fixer(self.n, args())
        self.assertNotIn("fixer", self.roles())

        def fixer(box, prompt):
            self.assertIn("[gain]", prompt)
            self.assertIn("answer: B", prompt)
            self.assertIn("(none to fix: only the answers)", prompt)
            return {"result": "The gain is the plan's already: nothing to change.", "total_cost_usd": 0.5}, "ok"
        self.w.agents["fixer"] = fixer
        self.w.advance(minutes=3)
        self.w.comment(F, self.n, MAINTAINER, "gain: B")
        factory.do_fixer(self.n, args())
        self.assertEqual(self.roles().count("fixer"), 1)
        self.assertNotIn("needs-human", self.pr_labels())       # answers only, no change: not stuck
        self.assertNotIn("awaiting-input", self.w.dock_issue(7)["labels"])
        self.assertTrue(any("no change" in t for t in self.comments(factory.FIX_MARK.format(
            self.w.head(F, "agent/tiny")))))
        self.assertEqual(self.fixer_due(), [])

    def test_a_round_waiting_on_an_old_commit_ends_and_is_given_back(self):
        self.review(reviews(QUESTION))
        factory.do_fixer(self.n, args())                        # asks
        self.assertIn("review-fix", self.pr_labels())
        self.w.advance(minutes=3)
        self.w.push_as_someone(F, "agent/tiny", "modules/tiny/NOTES.md", "the maintainer's note\n")
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")
        factory.main(["authorize", str(self.n), "--role", "reviewer"])
        self.review(reviews(finding("f1", "should_fix", "The note names the wrong key.")))
        self.assertNotIn("review-fix", self.pr_labels())        # no fixer ran in it: the round is given back
        self.assertNotIn("awaiting-input", self.w.dock_issue(7)["labels"])
        (text,) = self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))
        self.assertIn("The review round starts", text)


class Nothing(Base):
    def test_no_findings_start_nothing(self):
        self.review(reviews())
        (text,) = self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))
        self.assertIn("No findings.", text)
        self.assertNotIn("review round", text)
        self.assertEqual(self.fixer_due(), [])

    def test_a_plain_markdown_review_is_posted_and_starts_nothing(self):
        self.review(lambda box, p: ({"result": "## Review\n1. `x.c:1` **must fix** something",
                                     "total_cost_usd": 0.3}, "ok"))
        self.assertEqual(len(self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))), 1)
        self.assertEqual(self.fixer_due(), [])

    def test_a_review_that_is_not_a_review_is_not_posted(self):
        self.review(lambda box, p: ({"result": json.dumps({"findings": [{"severity": "nit", "text": "x"}]}),
                                     "total_cost_usd": 0.3}, "ok"))
        self.assertEqual(self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny"))), [])
        self.assertIn("reviewer on #", factory.read_status().get("problem") or "")
        self.assertEqual(self.fixer_due(), [])

    def test_needs_human_blocks_the_round(self):
        self.review(reviews(finding("f1", "must_fix", "A division by zero.")))
        self.w.factory_prs()[self.n]["labels"].add("needs-human")
        self.assertEqual(self.fixer_due(), [])
        factory.do_fixer(self.n, args())
        self.assertNotIn("fixer", self.roles())
        self.assertNotIn("review-fix", self.pr_labels())

    def test_the_days_ceiling_holds_the_round_without_using_it(self):
        self.review(reviews(finding("f1", "must_fix", "A division by zero.")))
        self.w.operators([MAINTAINER], daily_usd=1)
        factory.do_fixer(self.n, args())
        self.assertNotIn("fixer", self.roles())
        self.assertNotIn("review-fix", self.pr_labels())        # not spent: it starts when the day allows

    def test_a_pull_request_that_is_not_the_factorys_job_gets_no_round(self):
        factory.job_for_pr(F, self.n).set(branch="agent/other")    # the pull request's branch is not the job's
        factory.main(["authorize", str(self.n), "--role", "reviewer"])  # reviewed: an operator asked for it
        self.review(reviews(finding("f1", "must_fix", "A division by zero.")))
        (text,) = self.comments(factory.REVIEW_MARK.format(self.w.head(F, "agent/tiny")))
        self.assertNotIn("review round", text)                  # a second read only
        self.assertEqual(self.fixer_due(), [])


if __name__ == "__main__":
    unittest.main()
