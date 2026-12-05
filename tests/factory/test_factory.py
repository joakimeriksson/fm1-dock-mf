# SPDX-License-Identifier: GPL-3.0-only
"""tools/factory.py's orchestration, deterministic: fake GitHub, fake agents, fake check, fake launchd and clock
(fakes.py), real git on local bare repositories. No network, no agent, no money.

  python3 -m unittest discover -s tests/factory -v"""
import json
import os
import signal
import stat
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from fakes import BUGGY, GOOD, args, builder_writes, factory  # noqa: E402

F, D, R = factory.FACTORY_REPO, factory.DOCK_REPO, factory.FACTORY_REPO


class Base(unittest.TestCase):
    def setUp(self):
        self.w = fakes.World()
        factory.update_status(open=True, since="earlier")

    def build(self, n=7, **kw):
        factory.do_builder(n, args(**kw))

    def prs(self):
        return list(self.w.factory_prs().values())


class Builder(Base):
    def test_builds_once_and_publishes(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        prs = self.prs()
        self.assertEqual(len(prs), 1)
        self.assertEqual(prs[0]["head"], "agent/tiny")
        files = self.w.files_of(F, "agent/tiny")
        self.assertEqual(sorted(files), ["modules/tiny/PLAN.md", "modules/tiny/module.cfg", "modules/tiny/spec.toml", "modules/tiny/tiny.c"])
        spec = self.w.show(F, "agent/tiny", "modules/tiny/spec.toml")
        self.assertIn(factory.sha(fakes.SPEC_TOML), spec)            # the approved spec, bound by its hash
        msg = fakes.run("git", "-C", self.w.bare[F], "log", "-1", "--format=%B", "agent/tiny")
        self.assertIn(f"Factory-Spec: {factory.sha(fakes.SPEC_TOML)}", msg)
        self.assertIn(f"Factory-Request: {R}#7", msg)
        self.assertIn("agent-building", self.w.dock_issue(7)["labels"])
        self.assertIn(factory.sha(fakes.SPEC_TOML)[:16], prs[0]["body"])
        self.assertEqual(sum(factory.BUILT_MARK.format(prs[0]["number"]) in c["body"]
                             for c in self.w.dock_issue(7)["comments"]), 1)
        self.build()                                                  # again: reconciled, nothing new
        self.assertEqual(len(self.prs()), 1)
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["planner", "builder"])

    def test_agent_sandbox_has_no_git_and_no_tokens(self):
        os.environ["GH_TOKEN"] = "ghp_" + "x" * 36
        try:
            self.w.request()
            seen = {}

            def agent(box, prompt):
                seen["git"] = (box / ".git").exists()
                seen["spec"] = (box / "modules/tiny/spec.toml").read_text()
                return builder_writes(GOOD)(box, prompt)
            self.w.agents["builder"] = agent
            self.build()
        finally:
            del os.environ["GH_TOKEN"]
        call = self.w.agent_calls[0]
        self.assertFalse(seen["git"])
        self.assertIn(factory.sha(fakes.SPEC_TOML), seen["spec"])
        self.assertNotIn("GH_TOKEN", call["env"])
        self.assertEqual(call["env"]["HBSIM_DOCKER"], "1")
        bash = [t for t in call["tools"] if t.startswith("Bash(")]
        self.assertTrue(all(str(factory.FACTORY) in t for t in bash if "check_module" in t or "hbsim" in t))
        self.assertFalse(any(t.startswith("Bash(git") for t in call["tools"]))
        dock = Path(call["dock"])
        self.assertFalse(os.stat(dock / "firmware/dock/hb_module.h").st_mode & 0o222)   # fm1-dock read-only
        self.assertFalse(os.stat(dock / "firmware/dock").st_mode & 0o222)
        self.assertTrue(os.stat(dock / "build").st_mode & 0o200)
        self.assertTrue(factory.plist_path().is_relative_to(self.w.tmp))

    def test_crash_after_push_before_pr(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.w.fail_when(lambda a: a[:2] == ("pr", "create"))
        with self.assertRaises(fakes.Injected):
            self.build()
        self.assertTrue(self.w.head(F, "agent/tiny"))
        self.assertEqual(self.prs(), [])
        self.build()                                                  # restart: the PR, from the branch as it is
        self.assertEqual(len(self.prs()), 1)
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["planner", "builder"])                  # no rebuild

    def test_crash_after_pr_before_label(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.w.fail_when(lambda a: a[:2] == ("issue", "edit") and "agent-building" in a)
        with self.assertRaises(fakes.Injected):
            self.build()
        self.build()
        self.assertEqual(len(self.prs()), 1)
        self.assertIn("agent-building", self.w.dock_issue(7)["labels"])
        n = self.prs()[0]["number"]
        self.assertEqual(sum(factory.BUILT_MARK.format(n) in c["body"] for c in self.w.dock_issue(7)["comments"]), 1)
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["planner", "builder"])

    def test_crash_before_push_resumes_without_rebuild(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.w.fail_when(lambda a: "push" in a)
        with self.assertRaises(fakes.Injected):
            self.build()
        self.assertIsNone(self.w.head(F, "agent/tiny"))
        self.assertEqual(factory.Job("build-7").get("phase"), "verified")
        self.build()
        self.assertEqual(len(self.prs()), 1)
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["planner", "builder"])

    def test_never_overwrites_a_foreign_branch(self):
        self.w.request()
        w2 = self.w.tmp / "foreign"
        fakes.run("git", "clone", "-q", self.w.bare[F], w2)
        (w2 / "x.txt").write_text("someone's work\n")
        fakes.run("git", "add", "x.txt", cwd=w2)
        fakes.run("git", "commit", "-qm", "mine", cwd=w2)
        fakes.run("git", "push", "-q", "origin", "HEAD:refs/heads/agent/tiny", cwd=w2)
        theirs = self.w.head(F, "agent/tiny")
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(self.w.head(F, "agent/tiny"), theirs)
        self.assertEqual(self.w.agent_calls, [])
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])

    def test_closed_pr_is_not_rebuilt(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.prs()[0]["state"] = "CLOSED"
        self.w.dock_issue(7)["labels"].discard("agent-building")
        self.build()
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["planner", "builder"])
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])

    def test_approval_binds_to_the_spec(self):
        self.w.request(edit_after=True)                               # edited after agent-ready
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(self.w.agent_calls, [])
        self.w.request(n=8, approver="someone-else")
        self.build(n=8)
        self.assertEqual(self.w.agent_calls, [])
        self.w.request(n=9, approve=False)
        self.build(n=9)
        self.assertEqual(self.w.agent_calls, [])

    def test_attempts_are_limited_and_survive_restarts(self):
        self.w.request()
        self.w.agents["builder"] = lambda box, p: ({"result": "", "is_error": True, "subtype": "error_during"}, "ok")
        self.build()
        self.build()
        builds = lambda: len([c for c in self.w.agent_calls if c["role"] == "builder"])
        self.assertEqual(builds(), factory.BUILD_TRIES)
        self.build()
        self.assertEqual(builds(), factory.BUILD_TRIES)
        self.assertEqual(len([c for c in self.w.agent_calls if c["role"] == "planner"]), 1)    # planned once
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])

    def test_a_crashing_agent_counts(self):
        self.w.request()
        self.w.fail_when(lambda a: a == ("claude", "builder"), times=5)
        for _ in range(3):
            with self.assertRaises(fakes.Injected):
                self.build()
            if factory.Job("build-7").get("attempts") >= factory.BUILD_TRIES:
                break
        self.build()
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])
        self.assertEqual(factory.Job("build-7").get("attempts"), factory.BUILD_TRIES)


class Boundaries(Base):
    def rejected(self, files, why):
        self.w.request()
        self.w.agents["builder"] = builder_writes(dict(GOOD, **files))
        self.build()
        self.assertIsNone(self.w.head(F, "agent/tiny"), "nothing may be published")
        self.assertEqual(self.prs(), [])
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])
        stopped = [c["body"] for c in self.w.dock_issue(7)["comments"] if "factory:stopped" in c["body"]]
        self.assertEqual(len(stopped), 1)
        self.assertIn(why, stopped[0])

    def test_edit_outside_the_module(self):
        self.rejected({"CLAUDE.md": "new rules\n"}, "CLAUDE.md: changed outside modules/tiny/")

    def test_new_file_elsewhere(self):
        self.rejected({"tools/check_module.py": "import os\n"}, "tools/check_module.py: changed outside")

    def test_another_module(self):
        self.rejected({"modules/other/x.c": "int x;\n"}, "modules/other/x.c: changed outside")

    def test_symlink_in_the_module(self):
        self.rejected({"modules/tiny/passwd": None}, "modules/tiny/passwd: a symbolic link")

    def test_symlinked_module_directory(self):
        self.w.request()

        def agent(box, prompt):
            target = box / "elsewhere"
            target.mkdir()
            (target / "tiny.c").write_text("int x;\n")
            (box / "modules/tiny/spec.toml").rename(target / "spec.toml")
            (box / "modules/tiny/PLAN.md").rename(target / "PLAN.md")
            (box / "modules/tiny").rmdir()
            (box / "modules/tiny").symlink_to(target)
            return {"result": "", "total_cost_usd": 1}, "ok"
        self.w.agents["builder"] = agent
        self.build()
        self.assertIsNone(self.w.head(F, "agent/tiny"))
        self.assertIn("needs-human", self.w.dock_issue(7)["labels"])

    def test_spec_changed(self):
        self.rejected({"modules/tiny/spec.toml": "[module]\ndir = \"tiny\"\n[budgets]\ncpu_worst_pct = 99\n"},
                      "spec.toml: not the approved spec")

    def test_binary_file(self):
        self.rejected({"modules/tiny/rom.bin": bytes(range(256))}, "not UTF-8 text")

    def test_credential(self):
        self.rejected({"modules/tiny/notes.txt": "token ghp_" + "a" * 36 + "\n"}, "shaped like a credential")

    def test_hidden_file(self):
        self.rejected({"modules/tiny/.hooks": "x\n"}, "a name outside")

    def test_git_directory_in_sandbox(self):
        self.rejected({".git/config": "[core]\nfsmonitor = evil\n"}, ".git/config: changed outside")

    def test_build_output_is_ignored(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(dict(GOOD, **{"build/check/tiny/report.json": "{}"}))
        self.build()
        self.assertEqual(len(self.prs()), 1)
        self.assertNotIn("build/check/tiny/report.json", self.w.files_of(F, "agent/tiny"))


class Fixer(Base):
    def setUp(self):
        super().setUp()
        self.w.request()
        self.w.agents["builder"] = builder_writes(BUGGY)
        self.build()
        self.n = self.prs()[0]["number"]
        self.assertEqual(self.w.ci(F, "agent/tiny"), "failure")

    def fix(self):
        factory.do_fixer(self.n, args())

    def test_repairs_and_counts_before_running(self):
        def agent(box, prompt):
            self.assertIn("fix-1", self.w.factory_prs()[self.n]["labels"])     # claimed before the agent ran
            self.assertIn("466 Hz", prompt)
            return builder_writes(GOOD, result="Fixed the tuning: 440 Hz now.")(box, prompt)
        self.w.agents["fixer"] = agent
        before = self.w.head(F, "agent/tiny")
        self.fix()
        after = self.w.head(F, "agent/tiny")
        self.assertNotEqual(before, after)
        parent = fakes.run("git", "-C", self.w.bare[F], "rev-parse", f"{after}^").strip()
        self.assertEqual(parent, before)                              # a fast-forward
        self.assertEqual(self.w.ci(F, "agent/tiny"), "success")
        self.fix()                                                    # CI green now: nothing to do
        self.assertEqual(len([c for c in self.w.agent_calls if c["role"] == "fixer"]), 1)

    def test_crash_still_counts_and_limit_holds(self):
        self.w.fail_when(lambda a: a == ("claude", "fixer"), times=10)
        for i in (1, 2):
            with self.assertRaises(fakes.Injected):
                self.fix()
            self.assertIn(f"fix-{i}", self.w.factory_prs()[self.n]["labels"])
            factory.Job(f"fix-{self.n}-{self.w.head(F, 'agent/tiny')[:12]}").path.unlink()   # as if another Mac
        self.fix()
        self.assertIn("needs-human", self.w.factory_prs()[self.n]["labels"])

    def test_crash_before_push_resumes_without_rerunning(self):
        self.w.agents["fixer"] = builder_writes(GOOD, result="Fixed.")
        before = self.w.head(F, "agent/tiny")
        self.w.fail_when(lambda a: "push" in a)
        with self.assertRaises(fakes.Injected):
            self.fix()
        self.assertEqual(self.w.head(F, "agent/tiny"), before)
        self.fix()
        self.assertNotEqual(self.w.head(F, "agent/tiny"), before)
        self.assertEqual(len([c for c in self.w.agent_calls if c["role"] == "fixer"]), 1)
        self.assertEqual(self.w.factory_prs()[self.n]["labels"] & {"fix-1", "fix-2"}, {"fix-1"})

    def test_does_not_overwrite_a_push_meanwhile(self):
        def agent(box, prompt):
            self.w.push_as_someone(F, "agent/tiny", "modules/tiny/module.cfg", "name = TINY\nversion = 2\n")
            return builder_writes(GOOD)(box, prompt)
        self.w.agents["fixer"] = agent
        with self.assertRaises(RuntimeError):
            self.fix()
        cfg = self.w.show(F, "agent/tiny", "modules/tiny/module.cfg")
        self.assertIn("version = 2", cfg)                             # their commit stands

    def test_fixer_boundaries(self):
        self.w.agents["fixer"] = builder_writes(dict(GOOD, **{"config/sessions.json": "{}"}))
        before = self.w.head(F, "agent/tiny")
        self.fix()
        self.assertEqual(self.w.head(F, "agent/tiny"), before)
        self.assertIn("needs-human", self.w.factory_prs()[self.n]["labels"])


class Reviewer(Base):
    def test_review_is_bound_to_the_commit(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        n = self.prs()[0]["number"]
        self.w.agents["reviewer"] = lambda box, p: ({"result": "## Review\nfine", "total_cost_usd": 0.3}, "ok")
        self.assertEqual(factory.find_reviewer({}), [])               # no green CI yet
        self.w.ci(F, "agent/tiny", "success")
        item = factory.find_reviewer({})[0]
        factory.do_reviewer(item, args())
        sha1 = self.w.head(F, "agent/tiny")
        bodies = [c["body"] for c in self.w.factory_prs()[n]["comments"]]
        self.assertTrue(any(factory.REVIEW_MARK.format(sha1) in b for b in bodies))
        self.assertEqual(factory.find_reviewer({}), [])               # reviewed at this commit
        self.w.push_as_someone(F, "agent/tiny", "modules/tiny/module.cfg", "name = TINY\nversion = 3\n")
        self.assertEqual(factory.find_reviewer({}), [])               # new commit, CI not green yet
        self.w.ci(F, "agent/tiny", "success")
        self.assertEqual(factory.find_reviewer({}), [])               # not the factory's commit: no grant yet
        factory.main(["authorize", str(n), "--role", "reviewer"])     # an operator grants it on this commit
        self.assertEqual(len(factory.find_reviewer({})), 1)


class Triage(Base):
    def test_posts_once_across_a_crash(self):
        iss = self.w.request(approve=False)
        iss["comments"].clear()
        spec = f"## Draft spec\n```toml\n{fakes.SPEC_TOML}```\n"
        self.w.agents["triage"] = lambda box, p: ({"result": spec, "total_cost_usd": 0.4}, "ok")
        self.w.fail_when(lambda a: a[:2] == ("issue", "edit") and "triaged" in a)
        with self.assertRaises(fakes.Injected):
            factory.do_triage(7, args())
        factory.do_triage(7, args())
        self.assertEqual(sum(factory.SPEC_MARK in c["body"] for c in iss["comments"]), 1)
        self.assertIn("triaged", iss["labels"])
        self.assertEqual(len(self.w.agent_calls), 1)


class Budgets(Base):
    def test_daily_ceiling(self):
        factory.ledger({"phase": "end", "run": "a", "role": "builder", "item": "x", "cost_usd": 20.0})
        factory.ledger({"phase": "start", "run": "b", "role": "builder", "item": "y", "cap_usd": 25.0})  # unfinished
        self.assertAlmostEqual(factory.spent_today(), 45.0)
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(self.w.agent_calls, [])
        self.assertIn("ceiling", factory.read_status()["problem"])

    def test_run_cap_and_timeout_are_outcomes(self):
        self.w.request()
        self.w.agents["builder"] = lambda box, p: ({"is_error": True, "subtype": "error_max_budget_usd",
                                                   "total_cost_usd": 5.0}, "ok")
        self.build()
        self.assertEqual(factory.ledger_rows()[-1]["outcome"], "budget")
        self.assertIn("cap was used up", factory.read_status()["problem"])
        self.w.agents["builder"] = lambda box, p: ({"result": ""}, "timeout")
        self.build()
        self.assertEqual(factory.ledger_rows()[-1]["outcome"], "timeout")
        self.assertIn("stopped after", factory.read_status()["problem"])
        self.assertIsNone(factory.read_status()["working"])


class RealTimeout(unittest.TestCase):
    """factory._claude itself, with a stand-in `claude` that never finishes and leaves a grandchild"""
    def test_kills_the_whole_group(self):
        w = fakes.World()
        bin_ = w.tmp / "bin"
        bin_.mkdir()
        pidf = w.tmp / "grandchild.pid"
        (bin_ / "claude").write_text(f"#!/bin/sh\nsleep 300 &\necho $! > {pidf}\nwait\n")
        (bin_ / "claude").chmod(0o755)
        env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}")
        old = factory.HEARTBEAT_S
        factory.HEARTBEAT_S = 1
        beats = []
        try:
            t = time.monotonic()
            out, how = factory._claude("builder", "x", w.tmp, env, [], [w.tmp], 1, 3, lambda: beats.append(1))
        finally:
            factory.HEARTBEAT_S = old
        self.assertEqual(how, "timeout")
        self.assertLess(time.monotonic() - t, 30)
        self.assertTrue(beats)
        gpid = int(pidf.read_text())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(gpid, 0)


class Scheduling(Base):
    def test_open_close_idle(self):
        factory.update_status(open=False)
        factory.do_open(args())
        self.assertIn(factory.JOB, self.w.loaded)
        self.assertTrue(factory.plist_path().is_relative_to(self.w.tmp))     # never the real LaunchAgents
        self.assertIn("<string>tick</string>", factory.plist_path().read_text())
        self.assertEqual(factory.state_of(factory.read_status())[0], "idle")
        factory.do_close(args())
        self.assertNotIn(factory.JOB, self.w.loaded)
        self.assertEqual(factory.state_of(factory.read_status())[0], "closed")

    def test_close_lets_a_run_finish(self):
        factory.do_open(args())
        busy = factory.Locked("lock")                                 # a run under way
        factory.update_status(working={"what": "builder on issue-7", "since": "now",
                                       "heartbeat": self.w.t.isoformat(), "pid": os.getpid()})
        factory.do_close(args())
        self.assertIn(factory.JOB, self.w.loaded)                     # not unloaded under the run
        self.assertEqual(factory.state_of(factory.read_status())[0], "closing")
        busy.close()
        factory.update_status(working=None)
        factory.do_tick(args())                                       # (the run's own tick ends: it unloads)
        self.assertNotIn(factory.JOB, self.w.loaded)

    def test_tick_does_nothing_when_closed_and_stops_between_roles(self):
        factory.update_status(open=False)
        factory.do_tick(args())
        self.assertFalse(any(a[:2] == ("issue", "list") for a in self.w.log))
        factory.update_status(open=True)
        self.w.request(approve=False)["comments"].clear()            # a new request: triage's
        self.w.request(n=8)                                           # an approved one: the builder's
        self.w.agents["triage"] = lambda box, p: (factory.update_status(open=False) and
                                                  {"result": "nothing", "total_cost_usd": 0.1}, "ok")
        self.w.agents["builder"] = builder_writes(GOOD)
        factory.do_tick(args())
        self.assertEqual([c["role"] for c in self.w.agent_calls], ["triage"])   # closed during it: no builder

    def test_close_now_signals_a_manual_run(self):
        factory.do_open(args())
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        busy = factory.Locked("lock")
        factory.update_status(working={"what": "fixer on pr-3", "since": "now", "heartbeat": self.w.t.isoformat(),
                                       "pid": child.pid})
        factory.do_close(args(now=True))
        self.assertEqual(child.wait(10), -signal.SIGTERM)
        self.assertNotIn(factory.JOB, self.w.loaded)
        busy.close()

    def test_one_tick_at_a_time(self):
        held = factory.Locked("lock")
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        factory.do_tick(args())
        self.assertEqual(self.w.agent_calls, [])
        held.close()
        r = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import sys; sys.path.insert(0, {str(factory.FACTORY / 'tools')!r})
            import os; os.environ['FACTORY_HOME'] = {str(factory.HOME)!r}
            import factory; l = factory.Locked('lock', wait=False); print(l.got)""")],
            capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "True")
        held = factory.Locked("lock")
        r = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import sys; sys.path.insert(0, {str(factory.FACTORY / 'tools')!r})
            import os; os.environ['FACTORY_HOME'] = {str(factory.HOME)!r}
            import factory; l = factory.Locked('lock', wait=False); print(l.got)""")],
            capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "False")                   # another process is refused
        held.close()


class Status(Base):
    def test_states(self):
        st = {"open": True, "last_tick_iso": self.w.t.isoformat()}
        self.assertEqual(factory.state_of(st)[0], "idle")
        self.w.advance(minutes=31)
        self.assertEqual(factory.state_of(st)[0], "stale")
        st["working"] = {"what": "builder", "since": "x", "heartbeat": self.w.t.isoformat(), "pid": os.getpid()}
        self.w.advance(minutes=10)
        self.assertEqual(factory.state_of(st)[0], "busy")             # a long run is not offline: its heartbeat
        self.w.advance(minutes=20)
        self.assertEqual(factory.state_of(st)[0], "stale")
        st["working"]["pid"] = 2 ** 22 + 12345                        # died without clearing it
        st["working"]["heartbeat"] = self.w.t.isoformat()
        self.assertEqual(factory.state_of(st)[0], "stale")
        self.assertEqual(factory.state_of({"open": False, "working": None})[0], "closed")

    def test_heartbeat_during_a_run(self):
        self.w.request()

        def agent(box, prompt):
            st = factory.read_status()
            self.assertEqual(st["working"]["what"], "builder on issue-7")
            self.assertEqual(factory.state_of(st)[0], "busy")
            return builder_writes(GOOD)(box, prompt)
        self.w.agents["builder"] = agent
        self.build()
        self.assertIsNone(factory.read_status()["working"])

    def test_posting_status_never_stops_the_work(self):
        self.w.fail_when(lambda a: a[:2] == ("issue", "edit") and "--body" in a, times=100)
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        self.assertEqual(len(self.prs()), 1)
        self.assertIn("injected", factory.read_status()["status_error"])

    def test_a_failing_role_does_not_stop_the_tick(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.w.fail_when(lambda a: a[:2] == ("issue", "list") and "module-request" in a)
        factory.do_tick(args())
        self.assertEqual(len(self.prs()), 1)                          # the builder still ran
        self.assertIn("triage: Injected", factory.read_status()["problem"])

    def test_writes_are_atomic(self):
        factory.update_status(a=1)
        names = os.listdir(factory.HOME)
        self.assertFalse([n for n in names if n.startswith(".status.json.")])
        self.assertEqual(json.loads((factory.HOME / "status.json").read_text())["a"], 1)


class Accept(Base):
    def test_statuses_on_the_tested_commit_only(self):
        self.w.request()
        self.w.agents["builder"] = builder_writes(GOOD)
        self.build()
        n = self.prs()[0]["number"]
        with self.assertRaises(SystemExit):                           # CI not green: refused
            factory.do_accept(n, args(listened=True))
        self.w.ci(F, "agent/tiny", "success")
        sha1 = self.w.head(F, "agent/tiny")
        factory.do_accept(n, args(listened=True, note="clean, in tune"))
        self.assertEqual(self.w.status_of(sha1), {"factory/listened": "success"})
        sha2 = self.w.push_as_someone(F, "agent/tiny", "modules/tiny/module.cfg", "name = TINY\nversion = 4\n")
        self.assertEqual(self.w.status_of(sha2), {})                       # a new commit is not accepted
        self.assertEqual(factory.ledger_rows()[-1]["sha"], sha1)


class Inspect(unittest.TestCase):
    def test_rules(self):
        w = fakes.World()
        box = w.tmp / "box"
        (box / "modules/m").mkdir(parents=True)
        (box / "modules/m/spec.toml").write_text("S")
        (box / "README").write_text("r")
        before = factory.manifest(box)
        (box / "modules/m/ok.c").write_text("int x;\n")
        self.assertEqual(factory.inspect(box, before, "m", "S"), [])
        (box / "README").write_text("changed")
        os.mkfifo(box / "modules/m/fifo")
        bad = factory.inspect(box, before, "m", "S")
        self.assertTrue(any("README" in b for b in bad))
        self.assertTrue(any("fifo: not a regular file" in b for b in bad))
        (box / "modules/m/big.h").write_text("x" * (factory.MAX_FILE + 1))
        self.assertTrue(any("big.h" in b for b in factory.inspect(box, before, "m", "S")))


if __name__ == "__main__":
    unittest.main()
