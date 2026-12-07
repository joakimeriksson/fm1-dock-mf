# SPDX-License-Identifier: GPL-3.0-only
"""A world for tools/factory.py without GitHub, Claude, the toolchain or launchd: everything that leaves the process
goes through factory.S, and World replaces it. Git is real: the two repositories are local bare ones, so pushes,
branches, trailers and fetches are exercised as they are. The tests (test_factory.py) and the demonstration
(demo.py) use it. Nothing here is a live run: no network, no agent, no money."""
import datetime
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import factory  # noqa: E402

MAINTAINER = "maint"
SPEC_TOML = """[module]
name = "TINY"
dir = "tiny"
kind = "module"
base = "sine"

[budgets]
cpu_worst_pct = 10
ram_kib = 4
flash_kib = 16
polyphony = 1

[[accept]]
kind = "pitch"
note = 69
hz = 440.0
cents = 3
"""


def run(*cmd, cwd=None):
    return subprocess.run([str(c) for c in cmd], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Injected(RuntimeError):
    """a failure the test asked for"""


class World:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="factory-test-"))
        os.environ.pop("FACTORY_MAINTAINER", None)
        os.environ["FACTORY_QUIET"] = "1"
        os.environ.pop("FACTORY_DRY_STATUS", None)
        os.environ["GIT_AUTHOR_NAME"] = os.environ["GIT_COMMITTER_NAME"] = "test"
        os.environ["GIT_AUTHOR_EMAIL"] = os.environ["GIT_COMMITTER_EMAIL"] = "test@invalid"
        factory.HOME = self.tmp / "home"
        self.gh_user = MAINTAINER                       # who gh is signed in as
        factory.OPERATORS_FILE = self.tmp / "config" / "operators.toml"
        self.operators([MAINTAINER])
        self.t = datetime.datetime(2026, 12, 5, 10, 0, tzinfo=datetime.timezone.utc)
        self.bare = {factory.FACTORY_REPO: self.seed("mf", {"CLAUDE.md": "rules\n", "modules/README.md": "workshop\n",
                                                           "tools/check_module.py": "# trusted\n"}),
                     factory.DOCK_REPO: self.seed("dock", {"firmware/dock/hb_module.h": "/* contract */\n",
                                                           "modules/sine/sine.c": "/* sine */\n"})}
        self.issues = {factory.DOCK_REPO: {}, factory.FACTORY_REPO: {}}
        self.prs = {factory.DOCK_REPO: {}, factory.FACTORY_REPO: {}}
        self.runs, self.statuses, self.log = [], [], []
        self.next_num, self.next_id = 100, 5000
        self.loaded = set()
        self.fail = []                                  # [(predicate(args) -> bool, times)]
        self.agents = {"planner": lambda box, p: ({"result": PLAN, "total_cost_usd": 0.2, "num_turns": 6}, "ok")}
        #                                                 role -> fn(sandbox, prompt) -> (result dict, how)
        self.agent_calls = []
        self.verify_ok = lambda module_dir: "BUG" not in "".join(
            p.read_text() for p in Path(module_dir).rglob("*.c"))
        factory.S.gh = self.gh
        factory.S.claude = self.claude
        factory.S.verify = self.verify
        self.trusted = ("7" * 40, "")                   # the trusted checkout: (its commit, git status's changes)
        factory.S.trusted = lambda: self.trusted
        self.workflows = {r: {w} for r, w in factory.CHECK_WORKFLOW.items()}     # the ones GitHub knows
        factory.S.launchctl = self.launchctl
        factory.S.notify = lambda *a: None
        factory.S.remote = lambda repo: str(self.bare[repo])
        factory.S.now = lambda: self.t
        factory.S.sh = self.sh
        factory.S.which = lambda tool: f"/usr/local/bin/{tool}"
        factory.S.launch_agents = self.tmp / "LaunchAgents"

    def operators(self, logins, job_budget_usd=45, repos=None, mode=0o600, **limits):
        """the allowlist; limits: max_round_usd, max_run_usd, daily_usd (written as given: a str is a TOML string)"""
        f = factory.OPERATORS_FILE
        f.parent.mkdir(parents=True, exist_ok=True)
        repos = repos if repos is not None else [factory.FACTORY_REPO, factory.DOCK_REPO]
        f.write_text(f"operators = {json.dumps(logins)}\nrepos = {json.dumps(repos)}\n"
                     f"job_budget_usd = {job_budget_usd}\n" + "".join(f"{k} = {json.dumps(v)}\n"
                                                                    for k, v in limits.items()))
        f.chmod(mode)

    def status_of(self, sha):
        """the latest state of each context on sha"""
        out = {}
        for x in sorted((x for x in self.statuses if x["sha"] == sha), key=lambda x: x["id"]):
            out[x["context"]] = x["state"]
        return out

    def label(self, n, name, actor, repo=None, remove=False):
        """actor adds (or removes) a label on an fm1-dock issue: GitHub records who"""
        iss = self.issues[repo or factory.FACTORY_REPO][n]
        self.advance(minutes=1)
        (iss["labels"].discard if remove else iss["labels"].add)(name)
        iss["events"].append({"event": "unlabeled" if remove else "labeled", "label": {"name": name},
                              "actor": {"login": actor}, "created_at": self.iso()})

    def edit_issue(self, n, editor, body="(edited)"):
        iss = self.dock_issue(n)
        self.advance(minutes=1)
        iss["body"], iss["edited_at"], iss["editor"] = body, self.iso(), editor

    def fork_pr(self, repo, branch, files, owner="mallory"):
        """a pull request from a fork whose branch has the factory's name; its commit is kept under refs/forks/"""
        w = self.tmp / f"fork-{self.next_id}"
        self.next_id += 1
        run("git", "clone", "-q", self.bare[repo], w)
        for path, text in files.items():
            (w / path).parent.mkdir(parents=True, exist_ok=True)
            (w / path).write_text(text)
        run("git", "add", "-A", cwd=w)
        run("git", "commit", "-qm", "from a fork", cwd=w)
        self.next_num += 1
        ref = f"refs/forks/{self.next_num}"
        run("git", "push", "-q", "origin", f"HEAD:{ref}", cwd=w)
        self.prs[repo][self.next_num] = {"number": self.next_num, "title": "a fork", "body": "please", "state": "OPEN",
                                         "head": branch, "base": "main", "labels": set(), "comments": [],
                                         "author": {"login": owner}, "ref": ref, "fork": owner}
        return self.next_num

    # ---- time, failures

    def advance(self, **kw):
        self.t += datetime.timedelta(**kw)

    def iso(self):
        return self.t.strftime("%Y-%m-%dT%H:%M:%SZ")

    def fail_when(self, pred, times=1):
        self.fail.append([pred, times])

    def check_fail(self, args):
        for f in self.fail:
            if f[1] and f[0](args):
                f[1] -= 1
                raise Injected(f"injected failure: {' '.join(map(str, args))[:120]}")

    # ---- the repositories

    def seed(self, name, files):
        bare = self.tmp / f"{name}.git"
        run("git", "init", "-q", "--bare", "-b", "main", bare)
        w = self.tmp / f"{name}-seed"
        run("git", "clone", "-q", bare, w)
        for path, text in files.items():
            (w / path).parent.mkdir(parents=True, exist_ok=True)
            (w / path).write_text(text)
        run("git", "add", "-A", cwd=w)
        run("git", "commit", "-q", "-m", "seed", cwd=w)
        run("git", "push", "-q", "origin", "HEAD:main", cwd=w)
        return bare

    def head(self, repo, branch, ref=None):
        r = subprocess.run(["git", "-C", str(self.bare[repo]), "rev-parse", "--verify", "-q",
                            ref or f"refs/heads/{branch}"], capture_output=True, text=True)
        return r.stdout.strip() or None

    def files_of(self, repo, branch):
        return run("git", "-C", self.bare[repo], "diff", "--name-only", "main", branch).split()

    def show(self, repo, ref, path):
        return run("git", "-C", self.bare[repo], "show", f"{ref}:{path}")

    def merge(self, repo, n):
        """the maintainer merges pull request n (main fast-forwards to its head)"""
        p = self.prs[repo][n]
        run("git", "-C", self.bare[repo], "update-ref", "refs/heads/main", self.head(repo, p["head"]))
        p["state"] = "MERGED"

    def push_as_someone(self, repo, branch, path, text):
        """another person pushes to branch (the fixer must not overwrite it)"""
        w = self.tmp / f"other-{self.next_id}"
        self.next_id += 1
        run("git", "clone", "-q", "-b", branch, self.bare[repo], w)
        (w / path).parent.mkdir(parents=True, exist_ok=True)
        (w / path).write_text(text)
        run("git", "add", path, cwd=w)
        run("git", "commit", "-qm", "someone else", cwd=w)
        run("git", "push", "-q", "origin", f"HEAD:{branch}", cwd=w)
        return self.head(repo, branch)

    # ---- the world's actors

    def request(self, n=7, spec=SPEC_TOML, approve=True, approver=MAINTAINER, edit_after=False):
        """a request issue (in the factory) asking for a module, with the maintainer's spec comment, approved (agent-ready) or not"""
        iss = {"number": n, "title": "TINY please", "body": "a tiny synth", "state": "OPEN",
               "author": {"login": "someone"}, "labels": {"module-request"}, "comments": [], "events": []}
        self.issues[factory.FACTORY_REPO][n] = iss
        self.comment(factory.FACTORY_REPO, n, MAINTAINER, f"{factory.SPEC_MARK}\n## Draft spec\n```toml\n{spec}```\n")
        self.advance(minutes=5)
        iss["events"].append({"event": "labeled", "label": {"name": "module-request"},
                              "actor": {"login": MAINTAINER}, "created_at": self.iso()})
        if approve:
            self.label(n, "agent-ready", approver)
        if edit_after:
            self.advance(minutes=5)
            iss["comments"][-1]["updated_at"] = self.iso()
        return iss

    def comment(self, repo, n, who, body):
        item = self.issues[repo].get(n) or self.prs[repo][n]
        self.next_id += 1
        item["comments"].append({"id": self.next_id, "user": {"login": who}, "author": {"login": who}, "body": body,
                                 "created_at": self.iso(), "updated_at": self.iso()})

    def ci(self, repo, branch, conclusion=None, log="", sha=None):
        """CI on branch's head (or sha: a fork's): conclusion given, or the fake verify on the pushed module"""
        sha = sha or self.head(repo, branch)
        if conclusion is None:
            w = self.tmp / f"ci-{sha[:8]}"
            if not w.exists():
                run("git", "clone", "-q", self.bare[repo], w)
                run("git", "-C", w, "fetch", "-q", "origin", sha)
                run("git", "-C", w, "checkout", "-q", sha)
            mods = [d for d in (w / "modules").iterdir() if d.is_dir()]
            conclusion = "success" if all(self.verify_ok(d) for d in mods) else "failure"
            log = "" if conclusion == "success" else "check\tCheck\t  FAIL accept: tuning: 466 Hz, +100 cents"
        self.next_id += 1
        self.runs.append({"repo": repo, "branch": branch, "headSha": sha, "status": "completed",
                          "conclusion": conclusion, "databaseId": self.next_id, "log": log})
        return conclusion

    # ---- the seams

    def sh(self, *cmd, **kw):
        self.check_fail(cmd)
        return factory._sh(*cmd, **kw)

    def claude(self, role, prompt, cwd, env, tools, dirs, budget, timeout, heartbeat):
        self.check_fail(("claude", role))
        self.agent_calls.append({"role": role, "cwd": Path(cwd), "env": env, "tools": tools, "dock": dirs[0],
                                 "dirs": list(dirs), "prompt": prompt, "budget": budget})
        heartbeat()
        fn = self.agents.get(role)
        return fn(Path(cwd), prompt) if fn else ({"result": "", "is_error": True, "subtype": "no agent"}, "ok")

    def verify(self, module_dir, dock, out):
        self.check_fail(("verify",))
        ok = self.verify_ok(module_dir)
        return ok, "1 of 1 modules ready" if ok else "0 of 1 modules ready"

    def launchctl(self, *args):
        self.check_fail(("launchctl",) + args)
        if args[0] == "print":
            return 0 if factory.JOB in self.loaded else 113
        if args[0] == "bootstrap":
            self.loaded.add(factory.JOB)
        if args[0] == "bootout":
            self.loaded.discard(factory.JOB)
        return 0

    def gh(self, *args, check=True):
        self.check_fail(args)
        self.log.append(args)
        a = list(args)
        opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
        opts = lambda k: [a[i + 1] for i, x in enumerate(a) if x == k]
        repo = opt("-R")
        out = lambda v: json.dumps(v)
        if a[:2] == ["api", "user"]:
            return self.gh_user + "\n"
        if a[:2] == ["api", "graphql"]:
            f = dict(x.split("=", 1) for x in opts("-F"))
            i = self.issues[f"{f['o']}/{f['r']}"][int(f["n"])]
            return out({"data": {"repository": {"issue": {"lastEditedAt": i.get("edited_at"),
                                                          "editor": {"login": i["editor"]} if i.get("editor") else None}}}})
        if a[0] == "api":
            path = a[1]
            if "/commits/" in path and path.endswith("/statuses"):
                sha = path.split("/")[-2]
                return out([{"context": x["context"], "state": x["state"], "description": x["description"],
                             "creator": {"login": x["creator"]}, "created_at": x["created_at"], "id": x["id"]}
                            for x in reversed(self.statuses) if x["sha"] == sha])
            if path.endswith("/comments"):
                n = int(path.split("/")[-2])
                r = "/".join(path.split("/")[1:3])
                item = self.issues[r].get(n) or self.prs[r][n]          # GitHub serves a PR's comments here too
                return out([{k: c[k] for k in ("id", "user", "body", "created_at", "updated_at")}
                            for c in item["comments"]])
            if path.endswith("/events"):
                n = int(path.split("/")[-2])
                r = "/".join(path.split("/")[1:3])
                return out(self.issues[r][n]["events"])
            if "/statuses/" in path:
                sha = path.split("/")[-1]
                f = dict(x.split("=", 1) for x in opts("-f"))
                self.next_id += 1
                self.statuses.append({"sha": sha, "context": f["context"], "state": f["state"], "id": self.next_id,
                                      "description": f.get("description", ""), "creator": self.gh_user,
                                      "created_at": self.iso()})
                return "{}"
        kind, verb = a[0], a[1]
        if kind == "label":
            return ""
        if kind == "issue":
            items = self.issues[repo]
            if verb == "create":
                self.next_num += 1
                items[self.next_num] = {"number": self.next_num, "title": opt("--title"), "body": opt("--body"),
                                        "state": "OPEN", "author": {"login": MAINTAINER},
                                        "labels": set(opts("--label")), "comments": [], "events": []}
                return f"https://github.com/{repo}/issues/{self.next_num}\n"
            if verb == "list":
                lab = opt("--label")
                return out([{"number": i["number"], "labels": [{"name": l} for l in sorted(i["labels"])]}
                            for i in items.values() if i["state"] == "OPEN" and (not lab or lab in i["labels"])])
            n = int(a[2])
            if verb == "view":
                i = items[n]
                return out({**{k: i[k] for k in ("number", "title", "body", "state", "author")},
                            "labels": [{"name": l} for l in sorted(i["labels"])],
                            "comments": [{"author": c["author"], "body": c["body"]} for c in i["comments"]]})
            if verb == "edit":
                if "--body" in a:
                    items[n]["body"] = opt("--body")
                for l in opts("--add-label"):
                    items[n]["labels"].add(l)
                    items[n]["events"].append({"event": "labeled", "label": {"name": l},
                                               "actor": {"login": self.gh_user}, "created_at": self.iso()})
                for l in opts("--remove-label"):
                    if l in items[n]["labels"]:
                        items[n]["events"].append({"event": "unlabeled", "label": {"name": l},
                                                   "actor": {"login": self.gh_user}, "created_at": self.iso()})
                items[n]["labels"] -= set(opts("--remove-label"))
                return ""
            if verb == "comment":
                self.comment(repo, n, self.gh_user, opt("--body"))
                return ""
            if verb == "pin":
                return ""
        if kind == "pr":
            items = self.prs[repo]
            if verb == "create":
                self.next_num += 1
                br = opt("--head")
                items[self.next_num] = {"number": self.next_num, "title": opt("--title"), "body": opt("--body"),
                                        "state": "OPEN", "head": br, "base": opt("--base"),
                                        "labels": set(), "comments": [], "author": {"login": MAINTAINER}}
                return f"https://github.com/{repo}/pull/{self.next_num}\n"
            if verb == "list":
                st, head = opt("--state", "open"), opt("--head")
                res = []
                for p in items.values():
                    if (st != "all" and p["state"] != st.upper()) or (head and p["head"] != head):
                        continue
                    res.append(self.pr_json(repo, p))
                return out(res)
            n = int(a[2])
            p = items[n]
            if verb == "view":
                return out(self.pr_json(repo, p))
            if verb == "edit":
                if "--body" in a:
                    p["body"] = opt("--body")
                p["labels"] |= set(opts("--add-label"))
                p["labels"] -= set(opts("--remove-label"))
                return ""
            if verb == "comment":
                self.comment(repo, n, self.gh_user, opt("--body"))
                return ""
        if kind == "run":
            if verb == "list":
                if opt("--workflow") not in self.workflows.get(repo, ()):
                    raise RuntimeError(f"gh run list: HTTP 404: workflow {opt('--workflow')} not found on the default "
                                       f"branch (https://api.github.com/repos/{repo}/actions/workflows/...)")
                br = opt("--branch")
                rs = [r for r in reversed(self.runs) if r["repo"] == repo and r["branch"] == br]
                return out([{k: r[k] for k in ("databaseId", "headSha", "status", "conclusion")} for r in rs])
            if verb == "view":
                rid = int(a[2])
                return next(r["log"] for r in self.runs if r["databaseId"] == rid)
        raise AssertionError(f"fake gh: not modelled: {shlex.join(map(str, a))}")

    def pr_json(self, repo, p):
        sha = self.head(repo, p["head"], p.get("ref"))
        if sha:                                         # GitHub keeps refs/pull/N/head at the branch's head
            run("git", "-C", self.bare[repo], "update-ref", f"refs/pull/{p['number']}/head", sha)
        return {"number": p["number"], "title": p["title"], "body": p["body"], "state": p["state"],
                "headRefName": p["head"], "headRefOid": sha, "baseRefName": p["base"], "isDraft": True,
                "author": p["author"], "labels": [{"name": l} for l in sorted(p["labels"])],
                "isCrossRepository": bool(p.get("fork")),
                "headRepositoryOwner": {"login": p.get("fork") or repo.split("/")[0]},
                "files": [{"path": f} for f in (self.files_of(repo, sha) if sha else [])],
                "comments": [{"author": c["author"], "body": c["body"]} for c in p["comments"]]}

    # ---- conveniences

    def factory_prs(self):
        return self.prs[factory.FACTORY_REPO]

    def dock_issue(self, n):
        return self.issues[factory.FACTORY_REPO][n]


def args(**kw):
    """the parsed arguments factory.main would make"""
    import argparse
    d = dict(cmd="tick", role=None, n=None, base="main", dry_run=False, dock=False, spec=None,
             roles="triage,reviewer,fixer,builder", now=False, listened=False, hardware=False, note=None)
    d.update(kw)
    return argparse.Namespace(**d)


# ---- agents the tests script

def builder_writes(files, cost=1.5, result="## TINY: a tiny synth\nFor the request.\n"):
    """a builder agent that writes files (path -> text, or None to make a symlink to /etc/passwd) in its sandbox"""
    def fn(box, prompt):
        for path, text in files.items():
            p = box / path
            p.parent.mkdir(parents=True, exist_ok=True)
            if text is None:
                p.symlink_to("/etc/passwd")
            elif isinstance(text, bytes):
                p.write_bytes(text)
            else:
                p.write_text(text)
        return {"result": result, "total_cost_usd": cost, "num_turns": 9}, "ok"
    return fn


PLAN = "# Plan: TINY\n\n## Approach\nA sine at 440 Hz.\n\n## Steps\n1. tiny.c, then the check.\n"
GOOD = {"modules/tiny/module.cfg": "name = TINY\nversion = 1\n",
        "modules/tiny/tiny.c": "/* SPDX-License-Identifier: GPL-3.0-only */\nint tiny(void) { return 440; }\n"}
BUGGY = dict(GOOD, **{"modules/tiny/tiny.c": "/* SPDX-License-Identifier: GPL-3.0-only */\n"
                                             "int tiny(void) { return 466; /* BUG: a semitone sharp */ }\n"})
