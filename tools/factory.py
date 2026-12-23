#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The module factory's dispatcher: finds work on GitHub, runs the agent for it (headless Claude Code on this Mac),
checks what comes back, and publishes it. Agents never talk to GitHub and never touch git: this script reads the
issues and pull requests, commits, pushes (only ever agent/* branches, never by force), opens draft pull requests,
posts comments and sets labels. agents/README.md is the operating manual; this docstring is the reference.

  tools/factory.py open | close [--now] | status       the factory: a tick every TICK_S (launchd), or none
  tools/factory.py plan                                what a tick would do now; runs nothing
  tools/factory.py tick [--dry-run] [--roles R,...]    one round: at most one item per role
  tools/factory.py run ROLE N [--dry-run]              one role on one item now (triage/builder: request issue N;
                                                       fixer, reviewer: pull request N)
  tools/factory.py run builder 0 --spec F --dry-run    the builder on a local spec file (a trial; never published)
  tools/factory.py accept N --listened|--hardware [--note T]   the maintainer's verdict on PR N's head commit
  tools/factory.py authorize | revoke N --role reviewer|fixer [--budget USD]
                                                       an operator's grant on PR N's current head commit
  tools/factory.py labels | ledger | jobs

Authorization, deny by default: no agent starts unless an operator (OPERATORS_FILE, outside every worktree)
authorized it, as GitHub records it (who added a label, wrote a comment, set a commit status), bound to the
repository, the issue or PR, the role, the approved spec or commit, and a budget. Checked when work is found and
again just before the agent starts; any failure to verify denies. agents/README.md, Authorization.

One repository: modules are asked for (issues), built (agent/* branches, draft pull requests), checked, reviewed
and judged here, in the factory (FACTORY_REPO). fm1-dock (DOCK_REPO) uses what is built here: the factory reads its
tree (the host, the contract, its modules) to build against, and never writes to it, nor takes work from it.

Boundaries (enforced here, not only asked for in the prompts):
  - An agent works in a sandbox: a plain directory exported from git (no .git), so it can run no git and point git
    at nothing. fm1-dock's tree it reads is a fresh worktree made read-only (all but build/).
  - Its only commands are the TRUSTED checkout's tools/check_module.py and tools/hbsim.py (the checkout this script
    runs from), never copies it could edit; Claude Code runs with project settings only (none of the user's allow
    rules, hooks or plugins), no MCP servers, and an environment without GitHub tokens.
  - Afterwards every file of the sandbox is compared with the export: a change outside modules/<dir>/, a symlink, a
    special file, a binary or oversized file, something shaped like a credential, or a change to the approved
    spec.toml rejects the whole run (needs-human; nothing is published). Only modules/<dir>/'s regular files are
    copied into a worktree the agent never saw, and committed there by this script.
  - The check that decides is this checkout's tools/check_module.py on that commit, with a fresh fm1-dock tree.

Jobs resume: before working on a request, the request, the branch agent/<dir> and its pull requests are reconciled
(an open PR: nothing to do; a branch built from this spec without a PR: open the PR; a branch from another spec, or
a closed PR: needs-human). Local state (~/.fm1-factory/jobs/) keeps a built, verified commit across a crash, so a
failure while pushing or opening the PR does not rebuild. Pushes are plain (a fast-forward or a new branch), so they
never overwrite work. Approval binds to the spec: agent-ready must be added by an operator after the spec
comment's last edit, and the spec's SHA-256 is recorded in spec.toml, the commit trailers and the PR. Attempts are
counted before an agent runs (fixer: the fix-N label first), so a crash still counts.

Rounds: an operator's next-round on a request has triage draft round k's spec (marked factory:spec round=k) from
round k-1's and the comments since; approved with agent-ready like round 1, it is planned and built onto the last
round's open pull request (a fast-forward, at a head the factory pushed) or, once that was merged, a new branch
agent/<dir>-r<k> from main with a new version. Budgets: a spec's [budget] (usd for the round, <role>_run for one
run) within the allowlist's max_round_usd and max_run_usd; daily_usd there sets the day's ceiling.

Milestones: an approved spec may list its rounds in order ([[milestones]], tools/milestones.py) under its one
approval and one budget. Each after the first is built onto the same pull request without a new approval while the
check is green on its head, the review there has no must-fix open, no review round is under way, and the budget holds
a plan and a build; it stops and says why after a listen milestone, before one that redefines an earlier target, and
while a must-fix is open after the review rounds (REVIEW_ROUNDS: a later one only for a must fix still open), until an
operator's next-milestone (added after that comment). The next milestone's builder gets what the last review left
open. spec.toml's header names the milestone built, and the check holds the module to the criteria due by it.
agents/README.md, Milestones.

Scheduling: one lock for ticks and runs. close stops new work at once; a run under way finishes and the job is then
unloaded (close --now unloads at once, which kills the run: launchd stops the whole process group). Each agent run
has a time limit (TIMEOUT_S), a cost cap (BUDGET_USD) and must fit under the day's ceiling (DAILY_USD, counting each
run at its cap until it reports its cost). Status (status.json, written atomically; the pinned 'Factory status'
issue) says closed, closing, idle, busy, stale or failed; a status that cannot be posted never stops the work."""
import argparse
import datetime
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import traceback
from pathlib import Path

import milestones  # (tools/milestones.py: the spec's milestones, shared with the check)

FACTORY = Path(__file__).resolve().parents[1]          # the trusted checkout: its tools are the ones that judge
HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".fm1-factory"))
FACTORY_REPO = os.environ.get("FACTORY_REPO", "joakimeriksson/fm1-dock-mf")
DOCK_REPO = os.environ.get("FACTORY_DOCK_REPO", "joakimeriksson/fm1-dock")
CHECK_WORKFLOW = {FACTORY_REPO: "check.yml"}
MAX_OPEN = 2                                            # agent pull requests open at once
FIX_TRIES = 2                                           # fixer runs per pull request
REVIEW_ROUNDS = 2                                       # review rounds per pull request and round or milestone: a
#                                                         later one only while a must fix is still open
BUILD_TRIES = 2                                         # builder runs per request (a spec)
PLAN_TRIES = 2                                          # planner runs per spec
MAX_PLAN = 40_000                                       # characters of a plan kept (PLAN.md)
MAX_NOTES = 6_000                                       # characters of an attempt's progress notes carried forward
BUDGET_USD = {"triage": 2.0, "planner": 3.0, "reviewer": 5.0, "builder": 25.0, "fixer": 8.0}
TIMEOUT_S = {"triage": 900, "planner": 900, "reviewer": 2700, "builder": 5400, "fixer": 2700}
VERIFY_TIMEOUT_S = 2700
DAILY_USD = float(os.environ.get("FACTORY_DAILY_USD", "40"))
TICK_S = 600
HEARTBEAT_S = 300
MODEL = os.environ.get("FACTORY_MODEL", "")
JOB = os.environ.get("FACTORY_JOB", "se.fm1.factory")
STATUS_MARK = "<!-- factory:status -->"
SPEC_MARK = "<!-- factory:spec -->"                       # round 1's spec comment
SPEC_RE = re.compile(r"<!-- factory:spec(?: round=(\d+))? -->")   # any round's: round 1 has no number
ROUND_MARK = "<!-- factory:spec round={} -->"
QUESTIONS_MARK = "<!-- factory:questions {} round={} -->"   # the job asking (triage-8, build-8-r2, fix-...), its round
CLARIFY_USD, CLARIFY_ROUNDS = 6.0, 4                    # a clarification session's defaults (the allowlist may set)
MAX_QUESTIONS = 3                                       # a round asks at most this many
MAX_PAUSES = 2                                          # a build or fix job may stop to ask this often
MIN_RUN_USD = 0.5                                       # a triage run with less left than this does not start
PLAN_MARK = "<!-- factory:plan spec={} -->"
REVIEW_MARK = "<!-- factory:review sha={} -->"
BUILT_MARK = "<!-- factory:built pr={} -->"
ROUND_BUILT_MARK = "<!-- factory:built pr={} round={} -->"
MILESTONE_BUILT_MARK = "<!-- factory:built pr={} round={} milestone={} -->"
HOLD_MARK = "<!-- factory:hold {} -->"                  # a milestone's stop: the build job that finished it
FIX_MARK = "<!-- factory:fix sha={} -->"
SEVERITY = {"must_fix": "must fix", "should_fix": "should fix", "question": "question"}    # a review finding's
MAX_FINDINGS = 30                                       # a review's findings kept
RFIX_DONE = ("pushed", "no change", "failed", "rejected", "held", "stale")    # a review round that is over
STOP_MARK = "<!-- factory:stopped {} -->"
BOT = ("fm1 factory", "fm1-factory@users.noreply.github.com")      # the dispatcher's commits
MAX_FILE = 512 * 1024
MAX_MODULE = 4 * 1024 * 1024
NAME_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
SECRET = re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|sk-ant-[A-Za-z0-9_-]{20,}|"
                    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}")
MAX_POST = 60_000                                       # characters a posted text keeps (GitHub allows 65 536)
IGNORED = ("build/", ".DS_Store")                       # sandbox paths an agent may leave (never imported)
AGENT_ENV = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SHELL", "TERM",
             "JIELI_TOOLCHAIN", "FM1_LIVE", "HBSIM_IMAGE", "DOCKER_HOST", "DOCKER_CONTEXT", "ANTHROPIC_API_KEY",
             "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
LABELS = {                                              # all in the factory: requests and pull requests
    "module-request": ("1d76db", "a request for a new module: the triage agent drafts its spec"),
    "triaged": ("c5def5", "the triage agent posted a draft spec"),
    "agent-ready": ("0e8a16", "an operator approved the spec: the builder agent may start"),
    "agent-building": ("fbca04", "the builder agent has a pull request open for it"),
    "fix-1": ("f9d0c4", "the fixer agent ran once"),
    "fix-2": ("f9d0c4", "the fixer agent ran twice"),
    "review-fix": ("f9d0c4", "the review round: the fixer agent took the review's findings"),
    "review-fix-2": ("f9d0c4", "the second review round: the fixer agent took a must fix still open"),
    "awaiting-input": ("fbca04", "the factory asked questions here and waits for an answer"),
    "next-round": ("d4c5f9", "an operator asks for another round: triage drafts the next spec from the comments"),
    "next-milestone": ("d4c5f9", "an operator lets the factory go on past a milestone's stop"),
    "needs-human": ("b60205", "the agents stopped: the maintainer decides"),
    "factory-status": ("5319e7", "the factory's status issue: open or closed, and what it is doing"),
}


class Stop(Exception):
    """a job cannot go on without the maintainer (reason in str)"""


# ---- the seams: everything outside this process goes through S, so tests can replace it

def _sh(*cmd, cwd=None, check=True, env=None, input=None, timeout=None):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, env=env, input=input,
                       timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))[:200]}: {(r.stderr or r.stdout).strip()[-500:]}")
    return r.stdout


def _claude(role, prompt, cwd, env, tools, dirs, budget, timeout, heartbeat):
    """one headless Claude Code run: (output json, 'ok' | 'timeout'). In a session of its own, killed whole at
    timeout; heartbeat() every HEARTBEAT_S while it runs"""
    cmd = ["claude", "-p", "--output-format", "json", "--permission-mode", "dontAsk", "--no-session-persistence",
           "--setting-sources", "project", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--max-budget-usd", str(budget), *[x for d in dirs for x in ("--add-dir", str(d))], "--allowedTools", *tools]
    if MODEL:
        cmd += ["--model", MODEL]
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=cwd, env=env, text=True,
                             start_new_session=True)       # its own group: killed whole, on time or with us

        def kill():
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                    p.wait(20)
                    return
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    continue

        def on_signal(signum, frame):                   # launchd's bootout, close --now, Ctrl-C: the agent goes too
            kill()
            raise SystemExit(f"factory: stopped by signal {signum}")
        old = {sg: signal.signal(sg, on_signal) for sg in (signal.SIGTERM, signal.SIGINT)}
        try:
            p.stdin.write(prompt)
            p.stdin.close()
            end = time.monotonic() + timeout
            how = "ok"
            while True:
                try:
                    p.wait(timeout=max(1, min(HEARTBEAT_S, end - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= end:
                        kill()
                        how = "timeout"
                        break
                    heartbeat()
        finally:
            for sg, h in old.items():
                signal.signal(sg, h)
        out.seek(0)
        err.seek(0)
        text, etext = out.read(), err.read()
    try:
        return json.loads(text), how
    except json.JSONDecodeError:
        return {"result": "", "is_error": True, "subtype": f"exit {p.returncode}: {(etext or text)[-300:]}"}, how


def _verify(module_dir, dock, out):
    """the trusted check: this checkout's tools/check_module.py on module_dir (a worktree the agent never saw)"""
    env = dict(os.environ, FM1_DOCK=str(dock), HBSIM_DOCKER="1")
    try:
        r = subprocess.run([sys.executable, FACTORY / "tools" / "check_module.py", "--out", out, module_dir],
                           capture_output=True, text=True, env=env, timeout=VERIFY_TIMEOUT_S, cwd=FACTORY)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return False, f"check_module: no result after {VERIFY_TIMEOUT_S} s"


def _trusted():
    """the trusted checkout: (its commit, git status's list of what changed there: '' when clean)"""
    g = ("git", "-c", "core.fsmonitor=false", "-C", FACTORY)
    return _sh(*g, "rev-parse", "HEAD").strip(), _sh(*g, "status", "--porcelain", "--untracked-files=all").strip()


def _launchctl(*args):
    r = subprocess.run(["launchctl", *args], capture_output=True, text=True)
    return r.returncode


def _notify(title, text):
    if sys.platform == "darwin" and not os.environ.get("FACTORY_QUIET"):
        q = lambda x: x.replace("\\", "").replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{q(text)}" with title "fm1 factory" '
                        f'subtitle "{q(title)}"'], capture_output=True)


class S:
    sh = staticmethod(_sh)
    gh = staticmethod(lambda *a, check=True: _sh("gh", *a, check=check))
    claude = staticmethod(_claude)
    verify = staticmethod(_verify)
    trusted = staticmethod(_trusted)
    launchctl = staticmethod(_launchctl)
    notify = staticmethod(_notify)
    remote = staticmethod(lambda repo: f"https://github.com/{repo}.git")
    which = staticmethod(shutil.which)
    launch_agents = Path.home() / "Library" / "LaunchAgents"
    now = staticmethod(lambda: datetime.datetime.now().astimezone())


def ghj(*args):
    out = S.gh(*args)
    return json.loads(out) if out.strip() else None


def git(*args, cwd, check=True):
    """git as the dispatcher runs it: no hooks, no fsmonitor, never a prompt"""
    return S.sh("git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args, cwd=cwd, check=check,
                env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def stamp(t=None):
    return f"{t or S.now():%Y-%m-%d %H:%M %Z}"


# ---- small files, written atomically

def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Locked:
    """an exclusive flock on HOME/name (blocking, or not: .got)"""
    def __init__(self, name, wait=True):
        HOME.mkdir(parents=True, exist_ok=True)
        self.f = open(HOME / name, "a+")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            self.got = True
        except BlockingIOError:
            self.got = False

    def __enter__(self):
        return self

    def __exit__(self, *e):
        self.close()

    def close(self):
        if self.got:
            fcntl.flock(self.f, fcntl.LOCK_UN)
            self.got = False
        self.f.close()


def busy_elsewhere():
    """is a tick or a run holding the work lock?"""
    l = Locked("lock", wait=False)
    held = not l.got
    l.close()
    return held


class Job:
    """one job's local state (HOME/jobs/ID.json): what survives a crash"""
    def __init__(self, jid):
        self.id, self.path = jid, HOME / "jobs" / f"{jid}.json"
        self.d = json.loads(self.path.read_text()) if self.path.exists() else {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, **kw):
        self.d.update(kw, updated=stamp())
        write_atomic(self.path, json.dumps(self.d, indent=2) + "\n")


# ---- ledger and the day's ceiling

def ledger(entry):
    HOME.mkdir(parents=True, exist_ok=True)
    with Locked("ledger.lock"), open(HOME / "ledger.jsonl", "a") as f:
        f.write(json.dumps({"at": S.now().isoformat(timespec="seconds"), **entry}) + "\n")


def ledger_rows(day=None):
    f = HOME / "ledger.jsonl"
    rows = [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []
    return [r for r in rows if not day or r["at"].startswith(day)]


def spent_today():
    """the day's cost: each finished run's cost, and each started run without an end at its full cap"""
    rows = ledger_rows(S.now().date().isoformat())
    ended = {r["run"] for r in rows if r.get("phase") == "end"}
    return sum((r.get("cost_usd") or 0) for r in rows if r.get("phase", "end") == "end") + \
        sum(r.get("cap_usd", 0) for r in rows if r.get("phase") == "start" and r["run"] not in ended)


def daily_limit():
    """the day's ceiling: the allowlist's daily_usd, else FACTORY_DAILY_USD (default $40)"""
    try:
        return policy().get("daily_usd") or DAILY_USD
    except Denied:
        return DAILY_USD


def run_cap(role, g=None):
    """one run's cap: the approved spec's [budget] <role>_run (in the grant), else BUDGET_USD[role]"""
    return float(((g or {}).get("caps") or {}).get(role, BUDGET_USD[role]))


def budget_left(role, g=None):
    """(ok, why): may role start now under the day's ceiling (its run reserved at its cap)?"""
    spent, cap, limit = spent_today(), run_cap(role, g), daily_limit()
    if spent + cap > limit:
        return False, f"the day's ceiling: ${spent:.2f} of ${limit:.2f} spent or reserved, a {role} run may " \
                      f"cost ${cap:.2f}: nothing more starts today"
    return True, ""


# ---- status: status.json (atomic, under its lock) and the pinned issue

def read_status():
    f = HOME / "status.json"
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except json.JSONDecodeError:
        return {}


def update_status(**change):
    """change fields of status.json under its lock; returns the new state"""
    with Locked("status.lock"):
        st = read_status()
        st.update(change)
        write_atomic(HOME / "status.json", json.dumps(st, indent=2) + "\n")
        return st


def pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, TypeError):
        return False
    except PermissionError:
        return True


def state_of(st, t=None):
    """(state, fresh_until): closed, closing, idle, busy, stale; 'failed' is shown beside it (st['problem'])"""
    t = t or S.now()
    w = st.get("working")
    if w and w.get("pid") and not pid_alive(w["pid"]):
        w = None                                        # a run that died without clearing it
    beat = datetime.datetime.fromisoformat(w["heartbeat"]) if w else None
    tick = datetime.datetime.fromisoformat(st["last_tick_iso"]) if st.get("last_tick_iso") else None
    if not st.get("open"):
        return ("closing" if w else "closed"), None
    if w:
        fresh = beat + datetime.timedelta(seconds=3 * HEARTBEAT_S)
        return ("busy" if t <= fresh else "stale"), fresh
    if tick:
        fresh = tick + datetime.timedelta(seconds=3 * TICK_S)
        return ("idle" if t <= fresh else "stale"), fresh
    return "idle", None


def status_body(st):
    state, fresh = state_of(st)
    w = st.get("working") or {}
    head = {"closed": "\U0001F534 Closed", "closing": f"\U0001F7E0 Closing: {w.get('what', 'a run')} finishes first",
            "idle": "\U0001F7E2 Open, idle", "busy": f"\U0001F7E1 Open, busy: {w.get('what', '')}",
            "stale": "⚪ Open but not heard from: the Mac is asleep or offline"}[state]
    rows = [("Working on", f"{w['what']} since {w['since']}" if w else "nothing"),
            ("Last tick", st.get("last_tick") or "–"), ("Open since" if st.get("open") else "Closed since",
                                                         st.get("since") or "–"),
            ("Fresh until", stamp(fresh) + " (after that, read this page as stale)" if fresh else "–"),
            ("Agent pull requests open", f"{st.get('open_prs', '–')} of {MAX_OPEN}"),
            ("Spent today", f"${spent_today():.2f} of ${daily_limit():.2f}")]
    for k, v in sorted((st.get("awaiting") or {}).items()):
        rows.append(("Waiting for answers", f"{k}: {v}"))
    if st.get("problem"):
        rows.append(("⚠️ Last problem", st["problem"]))
    if st.get("last_run"):
        r = st["last_run"]
        rows.append(("Last run", f"{r['what']}: {r['outcome']} ({r['at']})"))
    return (f"{STATUS_MARK}\n## {head}\n\n| | |\n| --- | --- |\n" + "\n".join(f"| {a} | {b} |" for a, b in rows) +
            f"\n\nOpen, a maintainer's Mac runs a tick every {TICK_S // 60} minutes: triage drafts specs for "
            f"`module-request` issues on {FACTORY_REPO}, the builder starts on `agent-ready` ones, the fixer and the "
            f"reviewer follow the pull requests. A running agent updates this page every {HEARTBEAT_S // 60} "
            "minutes; past *Fresh until* nothing here is current.\n\n"
            "*Kept by `tools/factory.py`; do not edit: it is rewritten.*")


def status_issue():
    st = read_status()
    n = st.get("issue")
    if n and (ghj("issue", "view", str(n), "-R", FACTORY_REPO, "--json", "state") or {}).get("state") == "OPEN":
        return n
    items = ghj("issue", "list", "-R", FACTORY_REPO, "--state", "open", "--label", "factory-status", "-L", "5",
                "--json", "number") or []
    if items:
        n = items[0]["number"]
    else:
        url = S.gh("issue", "create", "-R", FACTORY_REPO, "--title", "Factory status", "--label", "factory-status",
                   "--body", f"{STATUS_MARK}\n(being set up)").strip()
        n = int(url.rsplit("/", 1)[1])
        S.gh("issue", "pin", str(n), "-R", FACTORY_REPO, check=False)
    update_status(issue=n)
    return n


def publish_status():
    """post status.json to the status issue; never raises (a failure is kept in status.json, and printed)"""
    if os.environ.get("FACTORY_DRY_STATUS"):
        return
    try:
        n = status_issue()
        S.gh("issue", "edit", str(n), "-R", FACTORY_REPO, "--body", status_body(read_status()))
        update_status(status_error=None)
    except Exception as e:                              # noqa: BLE001: status never stops the work
        msg = f"{type(e).__name__}: {str(e)[:200]}"
        try:
            update_status(status_error=f"{stamp()}: {msg}")
        except Exception:                               # noqa: BLE001
            pass
        print(f"  (status not posted: {msg})")


# ---- git: clones, worktrees, sandboxes

def clone(repo):
    d = HOME / "repos" / repo.split("/")[1]
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "-q", S.remote(repo), d, cwd=d.parent)
    git("fetch", "-q", "--prune", "origin", cwd=d)
    return d


def fetch_pr(repo, n):
    """the head of pull request n, fetched (also from a fork): its sha"""
    d = clone(repo)
    git("fetch", "-q", "origin", f"+refs/pull/{n}/head:refs/factory/pr/{n}", cwd=d)
    return git("rev-parse", f"refs/factory/pr/{n}", cwd=d).strip()


def remote_sha(repo, branch):
    out = git("ls-remote", "origin", f"refs/heads/{branch}", cwd=clone(repo)).split()
    return out[0] if out else None


def unlock_tree(p):
    for root, dirs, files in os.walk(p):
        os.chmod(root, 0o755)
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                os.chmod(fp, stat.S_IMODE(os.lstat(fp).st_mode) | stat.S_IWUSR)


def remove_tree(p):
    if p.exists() or p.is_symlink():
        unlock_tree(p)
        shutil.rmtree(p, ignore_errors=True)


def worktree(repo, name, start, branch=None):
    """a fresh worktree wt/NAME of repo at START (a sha or origin/...), on a new local branch BRANCH if given"""
    base = clone(repo)
    wt = HOME / "wt" / name
    git("worktree", "remove", "--force", wt, cwd=base, check=False)
    remove_tree(wt)
    git("worktree", "prune", cwd=base)
    wt.parent.mkdir(parents=True, exist_ok=True)
    if branch:
        git("worktree", "add", "-q", "-B", branch, wt, start, cwd=base)
    else:
        git("worktree", "add", "-q", "--detach", wt, start, cwd=base)
    return wt


def dock_tree(name="fm1-dock"):
    """fm1-dock's main, a fresh worktree, read-only but its build/: what an agent reads and what a check uses"""
    wt = worktree(DOCK_REPO, name, "origin/main")
    (wt / "build").mkdir(exist_ok=True)
    for root, dirs, files in os.walk(wt):
        if Path(root) == wt / "build" or (wt / "build") in Path(root).parents:
            continue
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                os.chmod(fp, stat.S_IMODE(os.lstat(fp).st_mode) & ~0o222)
        if Path(root) != wt:
            os.chmod(root, 0o555)
    return wt


def export(repo_dir, sha, dest):
    """the tree at sha as plain files in dest (no .git): an agent's sandbox. Its manifest: {path: (kind, sha256)}"""
    remove_tree(dest)
    dest.mkdir(parents=True)
    data = subprocess.run(["git", "-C", str(repo_dir), "archive", "--format=tar", sha], capture_output=True,
                          check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(dest, filter="data")
    return manifest(dest)


def manifest(root):
    """{relative path: (kind, sha256 or link target)} of every entry under root, links not followed"""
    out = {}
    for dirpath, dirs, files in os.walk(root):
        for name in dirs + files:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("link", os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                out[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ("dir", "")
            else:
                out[rel] = ("special", "")
    return out


def overlay(repo_dir, start, d, box):
    """what a later round's triage and planner read: main's tree (the rules, the tools, the docs as they are now)
    with modules/<d> as start has it (its open pull request's head). Its manifest"""
    export(repo_dir, "origin/main", box)
    remove_tree(box / "modules" / d)
    data = subprocess.run(["git", "-C", str(repo_dir), "archive", "--format=tar", start, f"modules/{d}"],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(box, filter="data")
    return manifest(box)


def merge_main(wt, k):
    """a stacked round's branch takes main first (a merge commit, never a rebase): its agents and its check work
    with today's rules and tools. Stop if it does not merge cleanly"""
    r = S.sh("git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", f"user.name={BOT[0]}",
             "-c", f"user.email={BOT[1]}", "merge", "-q", "--no-edit", "--no-verify", "origin/main", cwd=wt,
             check=False, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt, check=False).strip():
        git("merge", "--abort", cwd=wt, check=False)
        raise Stop(f"round {k}: main does not merge cleanly into the pull request's branch ({str(r)[:200]}): an "
                   "operator merges it by hand, or merges the pull request first")


AGENT_FILES = {"claude.md", "claude.local.md", "agents.md", "gemini.md"}   # read by agents as their instructions


def inspect(sandbox, before, d, spec_toml=None):
    """the rules for what an agent leaves: [violation, ...]. Outside modules/<d>/ nothing may change (build/ and
    .DS_Store are ignored, never imported); inside, only regular, small, text files with plain names, no credential,
    and spec.toml (and PLAN.md, if the tree had one) exactly as the dispatcher wrote them"""
    after = manifest(sandbox)
    mod = f"modules/{d}"
    bad = []
    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path):
            continue
        if path.startswith(IGNORED) or path in ("build",) or path.endswith("/.DS_Store") or "/__pycache__" in path \
                or path.startswith("__pycache__"):
            continue
        if path == mod and after.get(path, ("dir",))[0] == "dir":
            continue
        if not path.startswith(mod + "/"):
            bad.append(f"{path}: changed outside {mod}/")
    root = sandbox / mod
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        return bad + [f"{mod}: not a plain directory"]
    if not root.is_dir():
        return bad + [f"{mod}: missing"]
    total = 0
    for path, (kind, _) in sorted(after.items()):
        if not path.startswith(mod + "/"):
            continue
        rel = path[len(mod) + 1:]
        if "__pycache__" in rel.split("/") or rel.endswith(".DS_Store"):
            continue
        if not all(NAME_OK.match(c) for c in rel.split("/")):
            bad.append(f"{path}: a name outside [A-Za-z0-9_.+-] (or hidden)")
        if rel.split("/")[-1].lower() in AGENT_FILES:
            bad.append(f"{path}: a file agents load as instructions (the next agent in this directory would obey it)")
        if kind == "link":
            bad.append(f"{path}: a symbolic link")
        elif kind == "special":
            bad.append(f"{path}: not a regular file")
        elif kind == "file":
            b = (sandbox / path).read_bytes()
            total += len(b)
            if len(b) > MAX_FILE:
                bad.append(f"{path}: {len(b)} bytes (over {MAX_FILE}): a human adds large files")
            try:
                text = b.decode("utf-8")
            except UnicodeDecodeError:
                bad.append(f"{path}: not UTF-8 text: a human adds binary files")
                continue
            if SECRET.search(text):
                bad.append(f"{path}: contains something shaped like a credential")
    if total > MAX_MODULE:
        bad.append(f"{mod}: {total} bytes in all (over {MAX_MODULE})")
    plan = f"{mod}/PLAN.md"
    if plan in before and before.get(plan) != after.get(plan):
        bad.append(f"{plan}: not the plan as the planner wrote it (the dispatcher writes it; an agent may not change it)")
    if spec_toml is not None:
        f = root / "spec.toml"
        if not f.is_file() or f.is_symlink() or f.read_text(errors="replace") != spec_toml:
            bad.append(f"{mod}/spec.toml: not the approved spec (the dispatcher writes it; an agent may not change it)")
    return bad


def import_module(sandbox, wt, d):
    """copy modules/<d>/'s regular files (inspected already) from sandbox into the trusted worktree, replacing what
    was there; then make sure git sees changes there only"""
    src, dst = sandbox / "modules" / d, wt / "modules" / d
    remove_tree(dst)
    for dirpath, dirs, files in os.walk(src):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for name in files:
            p = Path(dirpath) / name
            if name == ".DS_Store" or p.is_symlink() or not p.is_file():
                continue
            q = dst / p.relative_to(src)
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(p.read_bytes())
    git("add", "-A", "--", f"modules/{d}", cwd=wt)
    stray = [ln for ln in git("status", "--porcelain", "--untracked-files=all", cwd=wt).splitlines()
             if not ln[3:].startswith(f"modules/{d}/")]
    if stray:
        raise Stop(f"the trusted worktree changed outside modules/{d}/: {stray[:3]}")
    return bool(git("diff", "--cached", "--name-only", cwd=wt).strip())


def commit(wt, subject, body, trailers):
    msg = subject + "\n\n" + (body.strip() + "\n\n" if body.strip() else "") + \
        "\n".join(f"{k}: {v}" for k, v in trailers.items()) + "\n"
    S.sh("git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", f"user.name={BOT[0]}",
         "-c", f"user.email={BOT[1]}", "commit", "-q", "--no-verify", "-F", "-", cwd=wt, input=msg,
         env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    return git("rev-parse", "HEAD", cwd=wt).strip()


def trailers_of(repo_dir, sha):
    msg = git("log", "-1", "--format=%B", sha, cwd=repo_dir)
    return dict(m.groups() for m in re.finditer(r"^(Factory-[A-Za-z]+): (.+)$", msg, re.M))


# ---- GitHub reads

def issue(n):
    return ghj("issue", "view", str(n), "-R", FACTORY_REPO, "--json", "number,title,body,labels,comments,state,author")


def pr(repo, n):
    return ghj("pr", "view", str(n), "-R", repo, "--json",
               "number,title,body,labels,headRefName,headRefOid,baseRefName,files,comments,isDraft,state,author,"
               "isCrossRepository,headRepositoryOwner")


def labels_of(item):
    return {l["name"] for l in item.get("labels", [])}


def comments_api(n):
    """request issue n's comments with their ids and edit times (REST)"""
    return ghj("api", f"repos/{FACTORY_REPO}/issues/{n}/comments", "--paginate") or []


def label_events(n, name):
    ev = ghj("api", f"repos/{FACTORY_REPO}/issues/{n}/events", "--paginate") or []
    return [e for e in ev if e.get("event") == "labeled" and e.get("label", {}).get("name") == name]


def check_run(repo, branch, sha):
    """the module check's latest run on sha: (status, conclusion, id) or None (also when repo has no such workflow
    yet: GitHub answers 404 until it has run once)"""
    try:
        runs = ghj("run", "list", "-R", repo, "--branch", branch, "--workflow", CHECK_WORKFLOW[repo], "-L", "10",
                   "--json", "databaseId,headSha,status,conclusion") or []
    except RuntimeError as e:
        if "HTTP 404" in str(e) and "workflow" in str(e):
            return None
        raise
    runs = [r for r in runs if r["headSha"] == sha]
    return (runs[0]["status"], runs[0]["conclusion"], runs[0]["databaseId"]) if runs else None


def prs_for(repo, branch):
    return ghj("pr", "list", "-R", repo, "--head", branch, "--state", "all", "-L", "10",
               "--json", "number,state,headRefOid") or []


def agent_prs():
    return [p for p in ghj("pr", "list", "-R", FACTORY_REPO, "--state", "open", "-L", "50",
                           "--json", "number,headRefName,headRefOid,labels") or []
            if p["headRefName"].startswith("agent/")]


# ---- GitHub writes (each one idempotent, or guarded by a mark)

def postable(text):
    """text as it may go to GitHub: never with something shaped like a credential (Stop), at most MAX_POST
    characters. Agents' texts are held back before this (agent()); this is the last gate for every text"""
    if SECRET.search(text):
        raise Stop("a text to post had something shaped like a credential in it, so it was not posted")
    return text if len(text) <= MAX_POST else \
        text[:MAX_POST] + f"\n\n[cut at {MAX_POST} characters: the rest is in the run's log on the factory's Mac]"


def say(repo, kind, n, body, a, mark=None):
    """a comment, once: with mark, not again if a comment carrying it exists"""
    body = postable(body)
    if mark:
        item = pr(repo, n) if kind == "pr" else ghj("issue", "view", str(n), "-R", repo, "--json", "comments")
        if any(mark in c["body"] for c in item.get("comments", [])):
            return
        body = f"{mark}\n{body}"
    if a.dry_run:
        print(f"  (dry run) comment on {repo} {kind} #{n}:\n" + "\n".join("    | " + ln for ln in body.splitlines()))
    else:
        S.gh(kind, "comment", str(n), "-R", repo, "--body", body)


def label(repo, kind, n, a, add=(), remove=()):
    args = [kind, "edit", str(n), "-R", repo, *[x for l in add for x in ("--add-label", l)],
            *[x for l in remove for x in ("--remove-label", l)]]
    if a.dry_run:
        print(f"  (dry run) gh {' '.join(args)}")
    else:
        S.gh(*args)


def stop(repo, kind, n, a, why, key):
    """the agents stop here: needs-human and one comment saying why (once per key)"""
    why = SECRET.sub("[held back]", why)
    print(f"  stop {repo}#{n}: {why}")
    label(repo, kind, n, a, add=["needs-human"])
    say(repo, kind, n, f"The factory stopped: {why}\n\nOver to the maintainer.", a, mark=STOP_MARK.format(key))


# ---- an agent run

def agent(role, data, sandbox, item, dock, recheck, module=None, read=()):
    """run role's agent in sandbox (fm1-dock's tree at dock and the directories in read: read-only): (text, entry);
    entry['outcome'] is ok, error, timeout, budget, denied or held (its text had something shaped like a credential:
    entry['why'] says so; the text stays in the run's log). recheck() -> grant is asked immediately before the agent
    starts: a denial (or any failure to verify) and nothing runs; the run's cap is the smaller of the role's and what
    the grant has left. The builder and fixer edit only modules/<module>/ and build/ in their sandbox; the reviewer
    edits nothing, and the builder, the fixer and the reviewer may run the factory's own check and harness"""
    if role in ("builder", "fixer") and not module:
        raise ValueError(f"{role}: which module it edits")
    try:
        g = recheck()
    except Exception as e:                          # noqa: BLE001: fail closed
        why = str(e) if isinstance(e, Denied) else f"could not verify authorization ({type(e).__name__}: {e})"
        ledger({"phase": "denied", "run": f"denied-{role}-{item}", "role": role, "item": item, "why": why[:300]})
        print(f"  denied just before the run: {why}")
        return "", {"outcome": "denied", "why": why}
    cap = round(min(run_cap(role, g), g["budget"]), 2)
    if cap <= 0:
        return "", {"outcome": "denied", "why": "the grant's budget is spent"}
    trusted = f"{sys.executable} {FACTORY}/tools"
    tools = ["Read", "Grep", "Glob"]
    checks = [f"Bash({trusted}/check_module.py:*)", f"Bash({trusted}/hbsim.py:*)",     # the factory's own copies
              f"Bash({trusted}/measure.py:*)",                                       # (it reads a render, writes nothing)
              f"Bash(python3 {FACTORY}/tools/check_module.py:*)", f"Bash(python3 {FACTORY}/tools/hbsim.py:*)",
              "Bash(ls:*)", "Bash(tail:*)", "Bash(head:*)", "Bash(wc:*)"]
    if role in ("builder", "fixer"):
        root = Path(sandbox).resolve()                  # //: an absolute path in a rule; Edit covers Write too
        tools += [f"Edit(/{root}/modules/{module}/**)", f"Edit(/{root}/build/**)", *checks]
    elif role == "reviewer":
        tools += checks                                 # it measures; it edits nothing
    where = ("Your working directory is fm1-dock-mf's main (no git); the pull request's tree is beside it, named "
             "below, and the check runs on that tree: the commands below. " if role == "reviewer" else
             f"Your working directory is a copy of fm1-dock-mf (no git). The check is "
             f"`{trusted}/check_module.py modules/<dir> --out build/check` and "
             f"`{trusted}/hbsim.py modules/<dir> [SCRIPT] --out build/hbsim`: run them exactly so. ")
    where += (f"A [[targets]] line the check does not measure is measured on a render with "
              f"`{trusted}/measure.py build/hbsim level|f0|peaks|onsets|decay --phase NAME | --at MS0 MS1` "
              "(its docstring has the options): name that command with the figure. ")
    prompt = (FACTORY / "agents" / f"{role}.md").read_text() + "\n\n# Your input\n\n" + where + \
        f"fm1-dock (the host, to read; read-only) is at {dock}, also $FM1_DOCK.\n\n" + data
    env = {k: os.environ[k] for k in AGENT_ENV if k in os.environ}
    env.update(FM1_DOCK=str(dock), FM1_FACTORY_ROLE=role, HBSIM_DOCKER="1")
    run_id = f"{S.now():%Y%m%d%H%M%S}-{role}-{item}"
    what = f"{role} on {item}"
    ledger({"phase": "start", "run": run_id, "role": role, "item": item, "cap_usd": cap, "grant": g["key"],
            "authorized_by": g["by"], "content": g["content"]})
    update_status(working={"what": what, "since": stamp(), "heartbeat": S.now().isoformat(), "pid": os.getpid()})
    publish_status()
    S.notify(f"{role} started", item)
    beats = {"n": 0}

    def heartbeat():
        beats["n"] += 1
        st = read_status()
        if st.get("working"):
            update_status(working=dict(st["working"], heartbeat=S.now().isoformat()))
        if beats["n"] % 2 == 0:
            publish_status()

    out, how = {}, "ok"
    try:
        out, how = S.claude(role, prompt, sandbox, env, tools, [dock, *read], cap, TIMEOUT_S[role], heartbeat)
    except Exception as e:                              # noqa: BLE001: recorded, then raised again below
        out = {"is_error": True, "subtype": f"{type(e).__name__}: {e}"}
        how = "crash"
        raise
    finally:
        sub = out.get("subtype") or ""
        outcome = ("timeout" if how == "timeout" else "budget" if "budget" in sub else
                   "error" if out.get("is_error") or how != "ok" else "ok")
        entry = {"phase": "end", "run": run_id, "role": role, "item": item, "grant": g["key"],
                 "cost_usd": out.get("total_cost_usd"),
                 "turns": out.get("num_turns"), "outcome": outcome, "subtype": sub[:200],
                 "secs": (out.get("duration_ms") or 0) / 1e3}
        ledger(entry)
        (HOME / "logs").mkdir(parents=True, exist_ok=True)
        (HOME / "logs" / f"{run_id}.json").write_text(json.dumps(out, indent=2))
        why = {"timeout": f"stopped after {TIMEOUT_S[role] // 60} min", "budget":
               f"its ${cap:.2f} cap was used up", "error": f"error: {sub[:120]}", "ok": "done"}[outcome]
        update_status(working=None, last_run={"what": what, "outcome": why, "at": stamp()},
                      **({"problem": f"{what}: {why} ({stamp()})"} if outcome != "ok" else {}))
        publish_status()
        S.notify(f"{role} {'finished' if outcome == 'ok' else outcome}", f"{item}: ${out.get('total_cost_usd') or 0:.2f}")
    text = (out.get("result") or "").strip()
    if entry["outcome"] == "ok" and SECRET.search(text):
        why = (f"the {role} agent's text had something shaped like a credential in it, so none of it was posted; "
               f"it is in the run's log on the factory's Mac ({run_id})")
        ledger({"phase": "held", "run": run_id, "role": role, "item": item, "why": why})
        update_status(problem=f"{what}: held back ({stamp()})")
        publish_status()
        return "", dict(entry, outcome="held", why=why)
    return text, entry


def fence(tag, text):
    return f"<{tag}>\n{text}\n</{tag}>\n"


# ---- the approved spec

def spec_block(text):
    """the spec's TOML (the first ```toml block of a spec comment, or a whole .toml file), parsed: (toml, data)"""
    m = re.search(r"```toml\n(.*?)```", text or "", re.S)
    toml = (m[1] if m else text or "").replace("\r\n", "\n").strip() + "\n"
    try:
        data = tomllib.loads(toml)
    except tomllib.TOMLDecodeError as e:
        raise Stop(f"the spec's TOML does not parse: {e}")
    d = data.get("module", {}).get("dir", "")
    if not re.fullmatch(r"[a-z0-9_]+", d):
        raise Stop("the spec has no [module] dir = \"...\" (lowercase letters, digits, _)")
    return toml, data


def draft_note(text):
    """a line under a drafted spec when its milestones cannot be built as written (else empty): the operator corrects
    it before agent-ready, rather than learn it from the builder's stop"""
    try:
        why = milestones.problem(spec_block(text)[1])
    except Stop:
        return ""
    return f"\n> **The factory's check of this draft:** {why}. Correct it before adding `agent-ready`.\n" if why else ""


def spec_file(toml, origin, milestone=""):
    """modules/<dir>/spec.toml as the dispatcher writes it: where it came from (and the milestone being built, for
    the check: tools/milestones.py), then the TOML exactly"""
    return f"# The spec the maintainer approved: {origin}\n# sha256 of the TOML below: {sha(toml)}\n{milestone}" + toml


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def approval(n, pol, ev):
    """the spec an operator approved for issue n: {toml, data, sha, origin}. ev: the operator's agent-ready event;
    the spec is the latest spec comment written by an operator, and the event must be after its last edit"""
    specs = [c for c in comments_api(n) if SPEC_RE.search(c["body"]) and c["user"]["login"] in pol["operators"]]
    if not specs:
        raise Denied(f"no spec comment (marked {SPEC_MARK}) written by an operator")
    c = specs[-1]
    k = int(SPEC_RE.search(c["body"])[1] or 1)
    if ev["created_at"] < c["updated_at"]:
        raise Denied(f"the spec was edited ({c['updated_at']}) after agent-ready was added ({ev['created_at']}): "
                     "an operator removes and adds agent-ready again to approve the spec as it is now")
    try:
        toml, data = spec_block(c["body"])
    except Stop as e:
        raise Denied(str(e))
    return {"toml": toml, "data": data, "sha": sha(toml), "dir": data["module"]["dir"], "round": k,
            "origin": f"{FACTORY_REPO}#{n}" + (f" round {k}" if k > 1 else "") + f", comment {c['id']} (edited "
                      f"{c['updated_at']}), agent-ready by {ev['actor']['login']} {ev['created_at']}"}


# ---- authorization: deny by default. Paid work needs an operator (the allowlist), proved by GitHub's own record of
# who did what (label events, comment authors, commit status creators), bound to the repository, the issue or pull
# request, the role, the approved content or commit, and a budget. Checked when work is found and again just before
# an agent starts; any doubt (no allowlist, an API error, a field missing) denies.

class Denied(Exception):
    """no valid authorization: no agent runs (the reason in str)"""


class BadSpec(Denied):
    """the approved spec cannot be built as it is (its [budget] or its [[milestones]]): the operator corrects it"""


class BadBudget(BadSpec):
    """the approved spec's [budget] is malformed or over the allowlist's limits: the operator corrects the spec"""


OPERATORS_FILE = Path(os.environ.get("FACTORY_OPERATORS",
                                     Path.home() / ".config" / "fm1-factory" / "operators.toml"))
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
AUTH = "factory/authorize-{}"                   # an operator's commit status: this role may run on this commit


def policy():
    """the operator allowlist (OPERATORS_FILE, outside every worktree and sandbox): {operators, repos, job_usd}"""
    f = OPERATORS_FILE
    try:
        st = os.lstat(f)
    except FileNotFoundError:
        raise Denied(f"no operator allowlist at {f}: nothing is authorized (agents/README.md, Authorization)")
    if not stat.S_ISREG(st.st_mode):
        raise Denied(f"{f} is not a regular file")
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise Denied(f"{f} must belong to this user and be writable by it alone")
    try:
        d = tomllib.loads(f.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise Denied(f"{f} does not parse: {e}")
    ops, repos, usd = d.get("operators"), d.get("repos"), d.get("job_budget_usd")
    lim = {k: d.get(k) for k in ("max_round_usd", "max_run_usd", "daily_usd", "clarify_usd")}
    rounds = d.get("clarify_rounds", CLARIFY_ROUNDS)
    if not isinstance(ops, list) or not ops or not all(isinstance(o, str) and LOGIN.match(o) for o in ops):
        raise Denied(f"{f}: operators must be a list of GitHub logins")
    if not isinstance(repos, list) or not all(isinstance(r, str) for r in repos):
        raise Denied(f"{f}: repos must be a list of owner/name")
    if not isinstance(usd, (int, float)) or usd <= 0:
        raise Denied(f"{f}: job_budget_usd must be a positive number")
    for k, v in lim.items():
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0):
            raise Denied(f"{f}: {k} must be a positive number")
    if not isinstance(rounds, int) or isinstance(rounds, bool) or not 1 <= rounds <= 10:
        raise Denied(f"{f}: clarify_rounds must be a whole number, 1 to 10")
    after_h, stops = d.get("default_after_h"), d.get("listen_stops", True)
    if after_h is not None and (not isinstance(after_h, (int, float)) or isinstance(after_h, bool) or after_h < 0):
        raise Denied(f"{f}: default_after_h must be a number of hours, 0 or more")
    if not isinstance(stops, bool):
        raise Denied(f"{f}: listen_stops must be true or false")
    return {"clarify_usd": float(lim["clarify_usd"] or CLARIFY_USD), "clarify_rounds": rounds,
            "default_after_h": None if after_h is None else float(after_h), "listen_stops": stops,
            "operators": set(ops), "repos": set(repos), "job_usd": float(usd),
            "max_round_usd": float(lim["max_round_usd"] or usd),
            "max_run_usd": float(lim["max_run_usd"] or max(BUDGET_USD.values())),
            "daily_usd": float(lim["daily_usd"]) if lim["daily_usd"] else None}


RUN_KEYS = {f"{r}_run": r for r in ("planner", "builder", "fixer", "reviewer")}


def spec_budget(data, pol):
    """a spec's [budget]: (the round's USD, {role: one run's cap}), within the allowlist's limits (Denied if not).
    No [budget]: the allowlist's job_budget_usd and the roles' default caps"""
    b = data.get("budget", {})
    if not isinstance(b, dict) or set(b) - {"usd", *RUN_KEYS}:
        raise BadBudget(f"the spec's [budget] may have usd and {', '.join(sorted(RUN_KEYS))}, nothing else")
    for k, v in b.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            raise BadBudget(f"the spec's [budget] {k} must be a positive number of USD")
    usd = float(b.get("usd", pol["job_usd"]))
    if usd > pol["max_round_usd"]:
        raise BadBudget(f"the spec asks for ${usd:.2f} for this round; the allowlist allows at most "
                     f"${pol['max_round_usd']:.2f} (max_round_usd): lower it in the spec, or raise the limit")
    caps = {r: float(b[k]) for k, r in RUN_KEYS.items() if k in b}
    over = {r: c for r, c in caps.items() if c > pol["max_run_usd"]}
    if over:
        raise BadBudget(f"the spec caps a {', '.join(over)} run above the allowlist's ${pol['max_run_usd']:.2f} a run "
                     "(max_run_usd): lower it in the spec, or raise the limit")
    return usd, caps


def acting(pol):
    """the gh login this dispatcher acts as: it must be an operator (it posts and pushes in their name)"""
    login = S.gh("api", "user", "-q", ".login").strip()
    if login not in pol["operators"]:
        raise Denied(f"gh is signed in as {login or '(nobody)'}, not an operator")
    return login


def need_repo(repo, pol):
    if repo not in pol["repos"]:
        raise Denied(f"{repo} is not in the allowlist's repos")


def label_event(repo, n, name):
    """the last labeled/unlabeled event of label name on issue n, if it is a 'labeled' (the label is on)"""
    ev = ghj("api", f"repos/{repo}/issues/{n}/events", "--paginate")
    if not isinstance(ev, list):
        raise Denied(f"no events for {repo}#{n}")
    ev = [e for e in ev if e.get("event") in ("labeled", "unlabeled") and (e.get("label") or {}).get("name") == name]
    return ev[-1] if ev and ev[-1]["event"] == "labeled" else None


def issue_edit(repo, n):
    """(lastEditedAt, editor login) of issue n's title or body, or (None, None) if never edited"""
    owner, name = repo.split("/")
    q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n)"
         "{lastEditedAt editor{login}}}}")
    d = ghj("api", "graphql", "-f", f"query={q}", "-F", f"o={owner}", "-F", f"r={name}", "-F", f"n={n}")
    i = d["data"]["repository"]["issue"]
    return i.get("lastEditedAt"), (i.get("editor") or {}).get("login")


def grant(repo, kind, n, role, content, budget, by, at, key=None):
    return {"key": key or f"{repo}#{n}:{role}:{content[:12]}", "repo": repo, "kind": kind, "number": n,
            "role": role, "content": content, "budget": round(budget, 2), "by": by, "at": at}


def grant_spent(key):
    rows = [r for r in ledger_rows() if r.get("grant") == key]
    ended = {r["run"] for r in rows if r.get("phase") == "end"}
    return sum((r.get("cost_usd") or 0) for r in rows if r.get("phase") == "end") + \
        sum(r.get("cap_usd", 0) for r in rows if r.get("phase") == "start" and r["run"] not in ended)


def authorize_issue(n, label, role, budget):
    """a request issue's authorization: label on it now, last added by an operator, the issue not edited by anyone
    else since, not stopped"""
    pol = policy()
    need_repo(FACTORY_REPO, pol)
    acting(pol)
    it = issue(n)
    if (it or {}).get("state") != "OPEN":
        raise Denied(f"{FACTORY_REPO}#{n} is not open")
    labs = labels_of(it)
    if "needs-human" in labs:
        raise Denied(f"{FACTORY_REPO}#{n} is labelled needs-human")
    if label not in labs:
        raise Denied(f"{FACTORY_REPO}#{n} has no {label} label")
    ev = label_event(FACTORY_REPO, n, label)
    if not ev or (ev.get("actor") or {}).get("login") not in pol["operators"]:
        raise Denied(f"{label} on {FACTORY_REPO}#{n} was not added by an operator")
    at, editor = issue_edit(FACTORY_REPO, n)
    if at and at > ev["created_at"] and editor not in pol["operators"]:
        raise Denied(f"{FACTORY_REPO}#{n} was edited by {editor} after an operator added {label}: an operator adds it "
                     "again to approve it as it is now")
    return pol, ev, grant(FACTORY_REPO, "issue", n, role, f"{label}@{ev['created_at']}", budget,
                          ev["actor"]["login"], ev["created_at"])


def authorize_triage(n):
    """a clarification session: the operator's module-request label (each time it is added: a session), bounded by
    the allowlist's clarify_usd (all its triage runs together) and clarify_rounds (every run, retries too)"""
    pol, ev, g = authorize_issue(n, "module-request", "triage", 0)
    key = f"{FACTORY_REPO}#{n}:triage:{ev['created_at']}"
    return dict(g, key=key, budget=round(max(0.0, pol["clarify_usd"] - grant_spent(key)), 2),
                rounds=sum(1 for r in ledger_rows() if r.get("phase") == "start" and r.get("grant") == key),
                max_rounds=pol["clarify_rounds"], session_usd=pol["clarify_usd"])


def authorize_round(n):
    """triage for the next round: next-round, added by an operator (that is the request for it)"""
    return authorize_issue(n, "next-round", "triage", BUDGET_USD["triage"])[2]


def triage_input(n, lab="module-request"):
    """what the triage agent reads: the issue as an operator approved it (with lab), its comments up to that moment,
    and later comments by operators only (a comment added since is not part of what was approved)"""
    pol, ev, _ = authorize_issue(n, lab, "triage", 0)
    it = issue(n)
    cs = [c for c in comments_api(n) if c["created_at"] < ev["created_at"] or c["user"]["login"] in pol["operators"]]
    return it, cs, pol["operators"], ev


def authorize_build(n):
    """(grant, approved spec): agent-ready by an operator after the operator's spec comment's last edit. The round's
    budget (the spec's [budget] usd, else the allowlist's job_budget_usd; never over max_round_usd) covers its plan,
    its builds, its fixes and its reviews; the spec's <role>_run caps one run"""
    pol, ev, _ = authorize_issue(n, "agent-ready", "builder", 0)
    ap = approval(n, pol, ev)
    try:
        usd, caps = spec_budget(ap["data"], pol)
    except BadBudget as e:
        raise BadBudget(str(e), ap["sha"][:12])
    why = milestones.problem(ap["data"])
    if why:
        raise BadSpec(f"the spec's milestones: {why}", ap["sha"][:12])
    ap["milestones"] = milestones.listed(ap["data"])
    key = f"{FACTORY_REPO}#{n}:build:{ap['sha'][:12]}"
    g = grant(FACTORY_REPO, "issue", n, "builder", ap["sha"], usd - grant_spent(key), ev["actor"]["login"],
              ev["created_at"], key=key)
    return dict(g, caps=caps, round_usd=usd), ap


def job_for_pr(repo, n):
    """the factory's own build job whose pull request is repo#n (local record): its latest round's, or None"""
    if repo != FACTORY_REPO:
        return None
    found = []
    for f in sorted((HOME / "jobs").glob("build-*.json")):
        try:
            d = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if d.get("pr") == n:
            found.append((d.get("round", 1), d.get("milestone", 1), f.stem))
    return Job(max(found)[2]) if found else None


def round_job(n, k, m=1):
    """request n's build job for round k, milestone m (round 1's first keeps its old name)"""
    return Job(f"build-{n}" + (f"-r{k}" if k > 1 else "") + (f"-m{m}" if m > 1 else ""))


def request_jobs(n):
    """request n's build jobs: [((round, milestone), Job)], in the order they were built"""
    out = []
    for f in (HOME / "jobs").glob(f"build-{n}*.json"):
        m = re.fullmatch(rf"build-{n}(?:-r(\d+))?(?:-m(\d+))?", f.stem)
        if m:
            out.append(((int(m[1] or 1), int(m[2] or 1)), Job(f.stem)))
    return sorted(out, key=lambda x: x[0])


def module_head(n):
    """the module as request n's last round left it: (sha or ref, open pull request or None, its job or None).
    The last round's pull request if it is open, else main"""
    jobs = [j for _, j in request_jobs(n) if j.get("pr")]
    if not jobs:
        return "origin/main", None, None
    p = pr(FACTORY_REPO, jobs[-1].get("pr"))
    if (p or {}).get("state") == "OPEN":
        return p["headRefOid"], p, jobs[-1]
    return "origin/main", None, jobs[-1]


# ---- milestones: an approved spec's rounds in order, under its one approval (tools/milestones.py: the format). The
# first is built like any round; each next one onto the last one's pull request without a new approval, while the check
# is green there, its review has no must-fix open, no review round is under way, and the spec's budget still holds a
# plan and a build. The factory stops and says why after a milestone marked listen, before one that redefines an
# earlier milestone's target, and while a must-fix is open; an operator's next-milestone, added after that comment,
# lets it go on. A spent budget is a stop no label lifts: more money is a new spec, approved again (next-round).

def step_name(ap, m=None):
    """'round 2', 'milestone 2 of 4 (kit)', 'round 2, milestone 2 of 4 (kit)', or '' (round 1, no milestones)"""
    k, ms = ap.get("round", 1), ap.get("milestones") or []
    m = m or ap.get("milestone", 1)
    return ", ".join(([f"round {k}"] if k > 1 else []) +
                     ([f"milestone {m} of {len(ms)} ({ms[m - 1]['name']})"] if ms else []))


def hold_comment(n, key):
    """the factory's stop comment on request n for key (a build job's id, or it with -spent), or None"""
    return next((c for c in comments_api(n) if HOLD_MARK.format(key) in c["body"]), None)


def lifted(n, c):
    """an operator's next-milestone on request n, added after stop comment c: its event, else None"""
    ev = label_event(FACTORY_REPO, n, "next-milestone")
    if ev and (ev.get("actor") or {}).get("login") in policy()["operators"] and ev["created_at"] > c["created_at"]:
        return ev
    return None


def milestone_step(n, ap, g):
    """what request n's approved spec builds next: {state, m, ...}. state: build (milestone m, new or under way;
    fresh: nothing of this spec built yet), wait (why: its check, its review or the review's round are not done), hold
    (why: reasons to stop; posted: said already), spent (why: the budget; nothing lifts it) or done"""
    k, ms = ap.get("round", 1), ap.get("milestones") or []
    jobs = [(km[1], j) for km, j in request_jobs(n) if km[0] == k and j.get("spec") == ap["sha"]]
    if not jobs:
        return {"state": "build", "m": 1, "fresh": True}
    m, j = jobs[-1]
    if j.get("phase") != "done":
        return {"state": "build", "m": m}
    if m >= max(1, len(ms)):
        return {"state": "done", "m": m}
    nxt, reasons, left = m + 1, [], []
    p = pr(FACTORY_REPO, j.get("pr")) if j.get("pr") else None
    if (p or {}).get("state") == "OPEN":             # (merged: the maintainer took it; closed: round_base stops)
        head = p["headRefOid"]
        if "needs-human" in labels_of(p):
            return {"state": "wait", "m": nxt, "why": f"{FACTORY_REPO}#{p['number']} is labelled needs-human"}
        run = check_run(FACTORY_REPO, p["headRefName"], head)
        if not run or run[0] != "completed" or run[1] != "success":
            return {"state": "wait", "m": nxt, "why": f"the check on {head[:7]} is not green"}
        rj = Job(f"review-{p['number']}-{head[:12]}")
        if not rj.get("posted"):
            return {"state": "wait", "m": nxt, "why": f"{head[:7]} has no review yet"}
        if review_fix_due(p):
            return {"state": "wait", "m": nxt, "why": "the review's round is under way"}
        left = [f for f in rj.get("findings") or [] if f.get("severity") in ("must_fix", "should_fix")]
        must = must_fix(rj)
        if must:
            reasons.append(f"the review of {head[:7]} has must-fix findings open: " +
                           ", ".join(f"`{f['id']}`" for f in must[:8]))
    need = run_cap("planner", g) + run_cap("builder", g)
    if g["budget"] < need:
        return {"state": "spent", "m": nxt, "job": j, "why": [(
            f"the spec's budget is spent: ${g['round_usd'] - g['budget']:.2f} of ${g['round_usd']:.2f}, and "
            f"milestone {nxt}'s plan and build may cost ${need:.2f}")]}
    listen = None
    if ms[m - 1].get("listen"):
        at = f": {FACTORY_REPO}#{p['number']} at {p['headRefOid'][:7]}" if (p or {}).get("state") == "OPEN" else ""
        if policy().get("listen_stops", True):
            reasons.append(f"milestone {m} ({ms[m - 1]['name']}) is a listen stop" + at)
        else:
            listen = f"milestone {m} ({ms[m - 1]['name']}) is ready to listen to{at}"
    reasons += [f"milestone {nxt} ({ms[nxt - 1]['name']}) changes `{what}`, a target of milestone {early}"
                for what, early in milestones.changes(ap["data"], nxt)]
    if not reasons:
        return {"state": "build", "m": nxt, "left": left, "at": head if left else None, "listen": listen}
    c = hold_comment(n, j.id)
    if c and lifted(n, c):
        return {"state": "build", "m": nxt, "lifted": True, "left": left, "at": head if left else None}
    return {"state": "hold", "m": nxt, "job": j, "why": reasons, "posted": bool(c)}


def post_hold(n, ap, st, a):
    """say once on request n why the factory stopped between two milestones"""
    j, nxt, ms = st["job"], st["m"], ap["milestones"]
    whys = "\n".join(f"- {w}" for w in st["why"])
    before = f"before {step_name(ap, nxt)}: {ms[nxt - 1]['what']}"
    if st["state"] == "spent":
        say(FACTORY_REPO, "issue", n, f"**The factory stopped** {before}\n\n{whys}\n\nNo label lifts this: for more, "
            "comment and add `next-round` (triage drafts the rest as a new spec, approved again).", a,
            mark=HOLD_MARK.format(j.id + "-spent"))
        return
    say(FACTORY_REPO, "issue", n, f"**The factory stopped** {before}\n\n{whys}\n\nTo go on, an operator adds "
        "`next-milestone` (after this comment): the next milestone is then planned and built under the same approval. "
        "To change course instead, comment and add `next-round`.", a, mark=HOLD_MARK.format(j.id))
    S.notify("FM-1 factory", f"#{n} stopped {before}"[:200])


def milestone_due(n):
    """request n, built already, has a milestone to build or a stop to say (its spec has milestones)"""
    res = authorized(authorize_build, n)
    if not res or not res[1].get("milestones"):
        return False
    st = milestone_step(n, res[1], res[0])
    return (st["state"] == "build" and not st.get("fresh")) or (st["state"] in ("hold", "spent") and not (
        hold_comment(n, st["job"].id + ("-spent" if st["state"] == "spent" else ""))))


def status_grant(repo, sha0, role, pol):
    """an operator's commit status AUTH.format(role) on sha0, the latest of that context: (login, budget), or None"""
    sts = ghj("api", f"repos/{repo}/commits/{sha0}/statuses")
    if not isinstance(sts, list):
        raise Denied(f"no statuses for {sha0[:7]}")
    sts = [x for x in sts if x.get("context") == AUTH.format(role)]
    if not sts:
        return None
    last = max(sts, key=lambda x: (x.get("created_at") or "", x.get("id") or 0))
    by = (last.get("creator") or {}).get("login")
    if last.get("state") != "success":
        return None                                 # revoked
    if by not in pol["operators"]:
        raise Denied(f"the latest {AUTH.format(role)} on {sha0[:7]} was set by {by}, not an operator")
    m = re.search(r"budget \$([0-9.]+)", last.get("description") or "")
    return by, min(float(m[1]) if m else BUDGET_USD[role], pol["job_usd"]), last.get("created_at") or ""


def authorize_pr(repo, n, role):
    """a pull request's authorization for role at its current head. A factory job's own PR: its head is a commit the
    factory pushed, its build's approval stands, its budget is not spent. Any other: an operator's commit status on
    that exact head (tools/factory.py authorize). The fixer works on factory jobs only, never on a fork"""
    if repo != FACTORY_REPO:
        raise Denied(f"{repo}: the factory works on its own pull requests only ({FACTORY_REPO}), never fm1-dock's")
    pol = policy()
    need_repo(repo, pol)
    acting(pol)
    p = pr(repo, n)
    if (p or {}).get("state") != "OPEN":
        raise Denied(f"{repo}#{n} is not open")
    if "needs-human" in labels_of(p):
        raise Denied(f"{repo}#{n} is labelled needs-human")
    sha0 = p["headRefOid"]
    owner = repo.split("/")[0]
    own_branch = p.get("isCrossRepository") is False and (p.get("headRepositoryOwner") or {}).get("login") == owner
    job = job_for_pr(repo, n)
    is_job = bool(job and own_branch and p["headRefName"] == job.get("branch"))
    if is_job and sha0 in job.get("pushed", []):
        g, ap = authorize_build(job.get("request"))
        if ap["sha"] != job.get("spec"):
            raise Denied(f"the request's approved spec changed since {repo}#{n} was built: an operator decides")
        if g["budget"] < run_cap(role, g):
            raise Denied(f"the round's budget is spent: ${g['round_usd'] - g['budget']:.2f} of ${g['round_usd']:.2f}")
        return dict(g, role=role, content=sha0)
    if role == "fixer" and not is_job:
        raise Denied(f"{repo}#{n} is not one of the factory's own jobs (a fork, another branch, or no local record): "
                     "the fixer works on those only")
    sg = status_grant(repo, sha0, role, pol)
    if not sg:
        raise Denied(f"no operator authorization for {role} on {repo}#{n} at {sha0[:7]}" +
                     (" (commits since the factory's last push)" if is_job else "") +
                     f": tools/factory.py authorize {n} --role {role}")
    key = f"{repo}#{n}:{role}:{sha0[:12]}"
    return grant(repo, "pr", n, role, sha0, sg[1] - grant_spent(key), sg[0], sg[2], key=key)


def bad_budget(n):
    """(why, key) when request n's approved spec is turned down for its [budget] alone, else None"""
    try:
        authorize_build(n)
    except BadSpec as e:
        return e.args[0], f"budget-{n}-{e.args[1] if len(e.args) > 1 else ''}"
    except Exception:                                   # noqa: BLE001: any other doubt is a plain denial
        return None
    return None


def authorized(fn, *a):
    """fn(*a), or None when it denies or fails (fail closed); the reason printed"""
    try:
        return fn(*a)
    except Denied as e:
        print(f"  denied: {e}")
    except Exception as e:                          # noqa: BLE001: verification that fails is a denial
        print(f"  denied: could not verify authorization ({type(e).__name__}: {str(e)[:160]})")
    return None


# ---- questions: an agent may ask before it goes on (triage before the spec; the planner, the builder and the fixer
# about a material ambiguity). Comments are only the conversation: the job's state decides what runs. Questions are
# posted once per round (a mark), answers are read from authorized answerers' comments by the dispatcher itself, and
# no agent runs while a question is open.

ANSWERERS_RE = re.compile(r"^\s*factory:\s*answerers\b(.*)$", re.M | re.I)
QID = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")
ANSWER_LINE = re.compile(r"^\s*(?:[-*]\s*)?[`*]{0,2}([A-Za-z][A-Za-z0-9_-]{0,23})[`*]{0,2}\s*[:=]\s*(\S.*?)\s*$",
                         re.M)
DEFAULTS_LINE = re.compile(r"^\s*defaults?\s*\.?\s*$", re.M | re.I)


def answerers(pol, cs):
    """who may answer the factory's questions on a request: the operators, and the logins named by the latest
    unedited 'factory: answerers @a @b' comment an operator wrote (an edited one counts for nothing: GitHub does not
    say who edited it). An answerer gives design answers only: approval, budgets and this list stay the operators'"""
    named = set()
    for c in sorted(cs, key=lambda c: c["created_at"]):
        m = ANSWERERS_RE.search(c["body"])
        if m and c["user"]["login"] in pol["operators"] and c["created_at"] == c["updated_at"]:
            named = {x for x in re.findall(r"@?([A-Za-z0-9][A-Za-z0-9-]{0,38})", m[1]) if LOGIN.match(x)}
    return set(pol["operators"]) | named


def read_answers(cs, asked_at, qs, who):
    """{id: {answer, by, at}} for questions qs, from comments by who written after asked_at (the latest line for an
    id wins; an edit counts at its edit time); a line 'defaults' takes the recommended default for the questions that
    comment leaves open. The factory's own comments are never answers"""
    ids = {q["id"]: q for q in qs}
    got = {}
    for c in sorted(cs, key=lambda c: (c["created_at"], c["id"])):
        if c["user"]["login"] not in who or c["created_at"] < asked_at or "<!-- factory:" in c["body"]:
            continue
        mine = {m[1].lower(): m[2][:1000] for m in ANSWER_LINE.finditer(c["body"]) if m[1].lower() in ids}
        if DEFAULTS_LINE.search(c["body"]):
            mine.update({i: f"(the recommended default) {ids[i].get('default') or ''}".strip() for i in ids
                         if i not in mine and i not in got})
        for i, text in mine.items():
            got[i] = {"answer": text, "by": c["user"]["login"], "at": c["updated_at"]}
    return got


def no_ping(text):
    """text as posted by the factory: an @login names a person without notifying them"""
    return re.sub(r"@(?=[A-Za-z0-9])", "@\u2060", text)


def structured(text):
    """an agent's structured result: a JSON object alone or in a ```json block, with status needs_input or
    spec_ready; None if the text holds none (a plain answer). ValueError if it holds one that is not valid"""
    raw = (text or "").strip()
    if raw.startswith("```json"):
        raw = raw[len("```json"):].lstrip()             # (a spec inside holds ``` fences of its own: decode, not cut)
    if not raw.startswith("{"):
        return None
    try:
        d = json.JSONDecoder().raw_decode(raw)[0]
    except json.JSONDecodeError as e:
        raise ValueError(f"its structured result is not JSON: {e}")
    if not isinstance(d, dict) or d.get("status") not in ("needs_input", "spec_ready"):
        raise ValueError("its structured result has no status needs_input or spec_ready")
    if d["status"] == "needs_input":
        d["questions"] = check_questions(d.get("questions"))
    else:
        if not isinstance(d.get("spec"), str) or "## Draft spec" not in d["spec"]:
            raise ValueError("spec_ready without a spec (a '## Draft spec' comment)")
        if [u for u in d.get("unresolved") or [] if u]:
            raise ValueError(f"spec_ready with blocking questions unresolved: {d['unresolved']}")
    return d


def check_questions(qs):
    """questions as an agent gives them, checked: 1 to MAX_QUESTIONS, each with a stable id, plain text, its why,
    choices with their consequence, a recommended default; whether an answer would change the approved spec"""
    if not isinstance(qs, list) or not 1 <= len(qs) <= MAX_QUESTIONS:
        raise ValueError(f"needs_input must ask 1 to {MAX_QUESTIONS} questions")
    out, seen = [], set()
    for q in qs:
        if not isinstance(q, dict) or not isinstance(q.get("id"), str) or not QID.match(q["id"]) or q["id"] in seen:
            raise ValueError(f"a question needs a unique id (a-z, 0-9, _ -, up to 24): {str(q)[:80]}")
        if not isinstance(q.get("question"), str) or not q["question"].strip():
            raise ValueError(f"question {q['id']} has no text")
        ch = q.get("choices") or []
        if not isinstance(ch, list) or len(ch) > 6 or not all(isinstance(c, dict) and isinstance(c.get("label"), str)
                                                               for c in ch):
            raise ValueError(f"question {q['id']}: choices must be up to 6 {{key, label, consequence}}")
        seen.add(q["id"])
        out.append({"id": q["id"], "question": q["question"][:500], "why": str(q.get("why") or "")[:500],
                    "choices": [{"key": str(c.get("key") or chr(65 + i))[:8], "label": c["label"][:200],
                                 "consequence": str(c.get("consequence") or "")[:300]} for i, c in enumerate(ch)],
                    "default": str(q.get("default") or "")[:200], "changes_spec": bool(q.get("changes_spec"))})
    return out


def questions_text(qs, k, who, intro):
    lines = [intro, "", f"Answer in a comment, one line per question, starting with its id: `{qs[0]['id']}: "
             f"{(qs[0]['choices'] or [{'key': 'A'}])[0]['key']}`, or the id and your own words. A line `defaults` "
             "takes the recommended answer for every question you leave out. Answers count from: "
             f"{', '.join(sorted(who))}.", ""]
    for q in qs:
        lines.append(f"**`{q['id']}`**: {q['question']}")
        if q["why"]:
            lines.append(f"  *Why it matters:* {q['why']}")
        lines += [f"  - **{c['key']}**: {c['label']}" + (f": {c['consequence']}" if c["consequence"] else "")
                  for c in q["choices"]]
        if q["default"]:
            lines.append(f"  *Recommended:* {q['default']}")
        if q["changes_spec"]:
            lines.append("  *An answer changes the approved spec: an operator approves it again before work goes on.*")
        lines.append("")
    return no_ping("\n".join(lines))


def ask(job, kind, num, qs, k, who, intro, a):
    """post round k's questions on issue or PR num, once (a crash posts them again only if they are not there), and
    record when: the answers count from that comment's time"""
    mark = QUESTIONS_MARK.format(job.id, k)
    say(FACTORY_REPO, kind, num, questions_text(qs, k, who, intro), a, mark=mark)
    if a.dry_run:
        return
    cs = comments_api(num)                              # (an issue's or a pull request's)
    at = next((c["created_at"] for c in cs if mark in c["body"]), None)
    job.set(asked_at=at or S.now().strftime("%Y-%m-%dT%H:%M:%SZ"), asked_on=[kind, num])
    label(FACTORY_REPO, "issue", job.get("request") or num, a, add=["awaiting-input"])


def waiting(key, what=None):
    """the status page's 'Waiting for answers': key -> 'what is asked, who answers' (None: no longer waiting)"""
    w = dict(read_status().get("awaiting") or {})
    if what:
        w[key] = what
    else:
        w.pop(key, None)
    update_status(awaiting=w)


def answered(job, who, cs):
    """the open questions' answers if every one is answered, else None (and the status says what is still open)"""
    qs = job.get("questions") or []
    got = read_answers(cs, job.get("asked_at") or "", qs, who)
    left = [q["id"] for q in qs if q["id"] not in got]
    waiting(job.id, f"{', '.join(left)} (answers from {', '.join(sorted(who))})" if left else None)
    return None if left else got


def pause(job, role, qs, a, kind, num, who):
    """a planner, builder or fixer asked: the job waits (its phase awaiting-input), the questions go on issue or
    PR num. A job asks MAX_PAUSES times at most"""
    k = job.get("pauses", 0) + 1
    if k > MAX_PAUSES:
        raise Stop(f"the {role} asked again after {MAX_PAUSES} rounds of questions: the maintainer decides")
    job.set(phase="awaiting-input", pauses=k, questions=qs, asked_role=role)
    ask(job, kind, num, qs, k, who, f"**The {role} agent stopped to ask** (it keeps its work so far; nothing runs "
        "until these are answered).", a)


def defaulted(job, who, cs):
    """the open questions' answers with the recommended default for each one still unanswered, once the operators'
    allowlist's default_after_h has passed since they were asked; None while they wait (no default_after_h, too
    soon, a question without a default, or one whose answer changes the approved spec: those stay the operators')"""
    h = policy().get("default_after_h")
    qs = job.get("questions") or []
    if h is None or not qs or not job.get("asked_at"):
        return None
    asked = datetime.datetime.strptime(job.get("asked_at"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.UTC)
    if (S.now() - asked).total_seconds() < h * 3600:
        return None
    got = read_answers(cs, job.get("asked_at"), qs, who)
    left = [q for q in qs if q["id"] not in got]
    if any(q["changes_spec"] or not q["default"] for q in left):
        return None
    at = S.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    return dict(got, **{q["id"]: {"answer": f"(the recommended default, unanswered after {h:g} h) {q['default']}",
                                  "by": "factory", "at": at} for q in left})


def resume(job, who, approved_at, a):
    """a paused job's answers, once all are in; None while it waits. An answer to a question that changes the spec
    needs an operator's approval (agent-ready) given after it: until then it waits, and says so once. With the
    allowlist's default_after_h, a question left unanswered that long takes its recommended default (said once)"""
    kind, num = job.get("asked_on") or ["issue", job.get("request")]
    cs = comments_api(num)
    ans = answered(job, who, cs)
    if not ans:
        ans = defaulted(job, who, cs)
        if not ans:
            return None
        took = [f"`{i}`: {v['answer']}" for i, v in ans.items() if v["by"] == "factory"]
        say(FACTORY_REPO, kind, num, "**No answer came, so the factory took the recommended answers** "
            "(the operators' `default_after_h`):\n\n" + "\n".join(f"- {t}" for t in took) +
            "\n\nThe work goes on with them. To change one, say so here: a comment and `next-round` on the request "
            "change course.", a, mark=f"<!-- factory:defaulted {job.id} {job.get('pauses')} -->")
    if any(q["changes_spec"] for q in job.get("questions") or []) and \
            (approved_at or "") <= max(x["at"] for x in ans.values()):
        say(FACTORY_REPO, kind, num, "An answer here changes the approved spec. An operator puts it into the spec "
            "(the spec comment on the request) and adds `agent-ready` again; the work goes on from there.", a,
            mark=f"<!-- factory:reapprove {job.id} {job.get('pauses')} -->")
        waiting(job.id, "an operator's approval of the spec with the answers in it")
        return None
    given = (job.get("answers_given") or []) + [{"questions": job.get("questions"), "answers": ans}]
    job.set(phase="answered", answers_given=given, questions=None)
    waiting(job.id)
    req = job.get("request") or num
    if "awaiting-input" in labels_of(issue(req) or {}):
        label(FACTORY_REPO, "issue", req, a, remove=["awaiting-input"])
    return ans


def answers_fence(job):
    given = job.get("answers_given") or []
    return fence("answers", "\n".join(f"[{q['id']}] {q['question']}\n  answer: {g['answers'][q['id']]['answer']}"
                                      for g in given for q in g["questions"] if q["id"] in g["answers"])) \
        if given else ""


def save_wip(box, d, job):
    """a paused builder's module files (inspected already), kept for its next run"""
    dst = HOME / "wip" / job.id
    remove_tree(dst)
    for f in (box / "modules" / d).rglob("*"):
        if f.is_file() and not f.is_symlink() and f.name not in ("spec.toml", "PLAN.md", ".DS_Store"):
            q = dst / f.relative_to(box / "modules" / d)
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(f.read_bytes())
    job.set(wip=str(dst))


def restore_wip(box, d, job):
    """the paused run's files into the next run's sandbox (beside the dispatcher's spec.toml and PLAN.md)"""
    src = Path(job.get("wip") or "/nonexistent")
    if not src.is_dir():
        return
    for f in src.rglob("*"):
        if f.is_file() and not f.is_symlink():
            q = box / "modules" / d / f.relative_to(src)
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(f.read_bytes())


# ---- the roles: find work (find_*), do one item (do_*)

def find_triage(st):
    items = ghj("issue", "list", "-R", FACTORY_REPO, "--state", "open", "--label", "module-request", "-L", "50",
                "--json", "number,labels") or []
    first = [i["number"] for i in items if not {"triaged", "agent-ready", "needs-human", "next-round"} & labels_of(i)
             and authorized(authorize_triage, i["number"]) and triage_due(i["number"])]
    rounds = [i["number"] for i in items if "next-round" in labels_of(i) and "needs-human" not in labels_of(i)
              and authorized(authorize_round, i["number"])]
    return first + rounds


def triage_due(n):
    """is there triage work on request n that is not waiting for someone? Awaiting input: only once every open
    question has an authorized answer that was not processed yet (reading comments costs nothing; a run does)"""
    job = Job(f"triage-{n}")
    if job.get("state") != "awaiting-input":
        return True
    pol = policy()
    cs = comments_api(n)
    got = answered(job, answerers(pol, cs), cs)
    return bool(got) and sha(json.dumps(got, sort_keys=True)) != job.get("answers_seen")


def conversation(job):
    """what was asked and answered so far, for triage's next round"""
    out = []
    for r in job.get("history") or []:
        for q in r["questions"]:
            ans = (r.get("answers") or {}).get(q["id"])
            out.append(f"[{q['id']}] {q['question']}\n  answer: " +
                       (f"{ans['answer']} (from {ans['by']})" if ans else "(none)"))
    return "\n".join(out)


def do_triage(n, a):
    if "next-round" in labels_of(issue(n) or {}):
        return do_round_triage(n, a)
    got = authorized(triage_input, n)
    if not got:
        return
    it, cs, ops, ev = got
    job = Job(f"triage-{n}")
    try:
        if any(SPEC_MARK in c["body"] and c["user"]["login"] in ops for c in cs):
            label(FACTORY_REPO, "issue", n, a, add=["triaged"], remove=[x for x in ["awaiting-input"]
                                                                         if x in labels_of(it)])
            job.set(state="awaiting-approval")      # posted before a crash: only the labels were missing
            waiting(job.id)
            return
        if job.get("state") == "posting":           # a crash between the run and its post: post, do not run again
            return publish_triage(n, job, a)
        pol = policy()
        all_cs = comments_api(n)
        who = answerers(pol, all_cs)
        if job.get("state") == "awaiting-input":
            ans = answered(job, who, all_cs)
            if not ans or sha(json.dumps(ans, sort_keys=True)) == job.get("answers_seen"):
                return                              # still waiting: nothing runs, nothing is spent
            hist = job.get("history") or []
            hist[-1]["answers"] = ans                   # (a run that fails is tried again: the rounds bound it)
            job.set(history=hist)
        g = authorize_triage(n)
        if g["rounds"] >= g["max_rounds"]:
            raise Stop(f"the clarification ran {g['rounds']} times (the allowlist's clarify_rounds) without a spec")
        if g["budget"] < MIN_RUN_USD:
            raise Stop(f"the clarification's budget is spent: ${g['session_usd'] - g['budget']:.2f} of "
                       f"${g['session_usd']:.2f} (the allowlist's clarify_usd)")
        last = g["rounds"] + 1 >= g["max_rounds"]
        data = fence("issue", f"{FACTORY_REPO}#{it['number']}: {it['title']}\n\n{it['body']}\n\n" + "\n\n".join(
            f"--- comment by {c['user']['login']}:\n{c['body']}" for c in cs if "<!-- factory:" not in c["body"])) + \
            (fence("questions and answers", conversation(job)) if job.get("history") else "") + \
            f"\nClarification run {g['rounds'] + 1} of at most {g['max_rounds']}" + \
            (": the last one. Return spec_ready, with your recommended defaults for anything still open.\n"
             if last else ".\n")
        job.set(state="clarifying", request=n, session=ev["created_at"])
        box = HOME / "sandbox" / f"triage-{n}"
        export(clone(FACTORY_REPO), "origin/main", box)
        text, entry = agent("triage", data, box, f"issue-{n}", dock_tree(), lambda: authorize_triage(n))
        if entry["outcome"] == "held":
            raise Stop(entry["why"])
        if entry["outcome"] != "ok":
            job.set(state="awaiting-input" if job.get("questions") else None)
            print(f"  triage #{n}: the run ended: {entry['outcome']}")
            return
        try:
            res = structured(text) or ({"status": "spec_ready", "spec": text} if "## Draft spec" in text else None)
            if not res:
                raise ValueError("neither questions nor a spec came back")
            if res["status"] == "spec_ready":
                spec_block(res["spec"])
            elif last:
                raise ValueError("it asked again in its last run")
        except (ValueError, Stop) as e:
            job.set(state="awaiting-input" if job.get("questions") else None)
            print(f"  triage #{n}: unusable ({e}); not posted")
            return
        job.set(state="posting", result=res,        # what to post survives a crash; the run is not repeated
                answers_seen=sha(json.dumps((job.get("history") or [{}])[-1].get("answers") or {}, sort_keys=True)))
        publish_triage(n, job, a)
    except Stop as e:
        waiting(job.id)
        stop(FACTORY_REPO, "issue", n, a, str(e), f"triage-{n}-{ev['created_at']}")


def publish_triage(n, job, a):
    """post what triage gave: round k's questions (awaiting-input) or the draft spec (awaiting-approval)"""
    res = job.get("result")
    if res["status"] == "needs_input":
        hist = job.get("history") or []
        k = len(hist) + (0 if hist and hist[-1].get("posting") else 1)
        if not (hist and hist[-1].get("posting")):
            hist.append({"round": k, "questions": res["questions"], "posting": True})
            job.set(history=hist)
        who = answerers(policy(), comments_api(n))
        ask(job, "issue", n, res["questions"], k, who, f"**Before drafting the spec, the factory needs a few answers** "
            f"(round {k}).", a)
        hist[-1].pop("posting", None)
        job.set(state="awaiting-input", questions=res["questions"], history=hist, answers_seen=None)
        return
    extra = "".join(f"\n**{t}:**\n" + "\n".join(f"- {x}" for x in res[k]) + "\n" for k, t in
                    (("decisions", "Decided in the conversation"), ("defaults", "Proposed defaults"),
                     ("human_checks", "Remaining human checks")) if res.get(k))
    say(FACTORY_REPO, "issue", n, f"{SPEC_MARK}\n{no_ping(res['spec'])}\n{no_ping(extra)}{draft_note(res['spec'])}"
        f"\n---\n*Drafted by the "
        f"triage agent of the module factory ({FACTORY_REPO}). To approve it as it stands, add `agent-ready`. To change "
        "it, edit this comment first: the builder builds the TOML of the latest of these comments by an operator, and "
        "only if an operator added `agent-ready` after its last edit.*", a)
    label(FACTORY_REPO, "issue", n, a, add=["triaged"],
          remove=["awaiting-input"] if "awaiting-input" in labels_of(issue(n) or {}) else [])
    job.set(state="awaiting-approval")
    waiting(job.id)


def do_round_triage(n, a):
    """round k > 1: the next spec of the same module, from the last approved one and the comments since, drafted
    on the module as it stands (the open pull request's head, else main). Approved like round 1: agent-ready"""
    got = authorized(triage_input, n, "next-round")
    if not got:
        return
    it, cs, ops, ev = got
    try:
        specs = [c for c in cs if SPEC_RE.search(c["body"]) and c["user"]["login"] in ops]
        if not specs:
            raise Stop("next-round, but this request has no spec yet: round 1 comes from module-request")
        last = specs[-1]
        k0 = int(SPEC_RE.search(last["body"])[1] or 1)
        if last["created_at"] > ev["created_at"]:       # drafted already; a crash left the labels
            label(FACTORY_REPO, "issue", n, a, remove=["next-round", "agent-ready", "agent-building"])
            return
        ptoml, pdata = spec_block(last["body"])
        d, k = pdata["module"]["dir"], k0 + 1
        start, p, _ = module_head(n)
        where = (f"its open pull request {FACTORY_REPO}#{p['number']} (branch `{p['headRefName']}`)" if p else
                 "main")
        box = HOME / "sandbox" / f"triage-{n}"
        repo = clone(FACTORY_REPO)
        if p:
            fetch_pr(FACTORY_REPO, p["number"])
            overlay(repo, start, d, box)                # main's rules and docs, the module as the PR has it
        else:
            export(repo, start, box)
        since = [c for c in cs if c["created_at"] > last["created_at"]]
        data = (fence("issue", f"{FACTORY_REPO}#{it['number']}: {it['title']}\n\n{it['body']}\n\n" + "\n\n".join(
            f"--- comment by {c['user']['login']}:\n{c['body']}" for c in since)) +
            fence("previous spec", ptoml) +
            f"\nRound {k} of this request. The module is modules/{d}/ in your working directory, as round {k0} left "
            f"it ({where}). The comments above are those since round {k0}'s spec.\n")
        text, entry = agent("triage", data, box, f"issue-{n}", dock_tree(), lambda: authorize_round(n))
        if entry["outcome"] == "held":
            raise Stop(entry["why"])
        if entry["outcome"] != "ok" or "## Draft spec" not in text:
            print(f"  triage #{n} round {k}: no spec came back ({entry['outcome']})")
            return
        try:
            _, data2 = spec_block(text)
        except Stop as e:
            print(f"  triage #{n} round {k}: the draft's TOML is unusable ({e}); not posted")
            return
        if data2["module"]["dir"] != d:
            print(f"  triage #{n} round {k}: the draft names modules/{data2['module']['dir']}, not modules/{d}; "
                  "not posted")
            return
        say(FACTORY_REPO, "issue", n, f"{text}\n{draft_note(text)}\n---\n*Round {k}, drafted by the triage agent "
            f"from round {k0}'s spec "
            f"and the comments since, on the module as it stands ({where}). It is the whole module as it should be "
            "after this round. To approve it as it stands, add `agent-ready`; to change it (the `[budget]` too), edit "
            "this comment first. Approving it builds onto the open pull request if there is one, else a new branch "
            "from main.*", a, mark=ROUND_MARK.format(k))
        label(FACTORY_REPO, "issue", n, a, remove=["next-round", "agent-ready", "agent-building"])
    except Stop as e:
        stop(FACTORY_REPO, "issue", n, a, str(e), f"round-{n}-{ev['created_at']}")


def find_builder(st):
    """an approved request to build (while fewer than MAX_OPEN agent pull requests are open), or a built one whose
    next milestone is due or whose milestones' stop is still to be said"""
    items = ghj("issue", "list", "-R", FACTORY_REPO, "--state", "open", "--label", "agent-ready", "-L", "20",
                "--json", "number,labels") or []
    out = []
    for i in items:
        labs, n = labels_of(i), i["number"]
        if "needs-human" in labs:
            continue
        if "agent-building" in labs:
            if milestone_due(n):
                out.append(n)
        elif st["open_agent_prs"] < MAX_OPEN and (authorized(authorize_build, n) or bad_budget(n)):
            out.append(n)
    return out[:1]


def money(n, ap):
    """the round's budget and what it has spent, for the PR's table: '$45.00, $6.07 spent' (or why not known)"""
    try:
        usd, _ = spec_budget(ap["data"], policy())
    except Denied as e:
        return f"not known ({str(e)[:80]})"
    key = f"{FACTORY_REPO}#{n}:build:{ap['sha'][:12]}"
    return f"${usd:.2f}, ${grant_spent(key):.2f} spent"


def milestone_row(ap):
    """the PR table's line on the spec's milestones: which this is, and what comes after it (empty without)"""
    ms, m = ap.get("milestones") or [], ap.get("milestone", 1)
    if not ms:
        return ""
    if m == len(ms):
        after = "the last: the maintainer listens and merges"
    elif ms[m - 1].get("listen"):
        after = f"next {ms[m]['name']}, after the maintainer listens (`next-milestone` on the request)"
    else:
        after = (f"next {ms[m]['name']}, by itself once the check is green, the review has no must-fix and the "
                 "budget holds")
    return f"| Milestone | {m} of {len(ms)}, {ms[m - 1]['name']}: {ms[m - 1]['what']}; {after} |\n"


def pr_body(text, n, ap, verdict):
    k = ap.get("round", 1)
    return ((text or f"For {FACTORY_REPO}#{n}.").strip() +
            f"\n\n---\n| | |\n| --- | --- |\n| Request | {FACTORY_REPO}#{n}" + (f", round {k}" if k > 1 else "") +
            f" |\n| Spec | `{ap['sha'][:16]}` ({ap['origin']}) |\n{milestone_row(ap)}| Budget | {money(n, ap)} |\n"
            f"| This Mac's check | {verdict} |\n| Listened | not yet: `tools/factory.py accept <PR> --listened` |\n"
            f"| Played on an FM-1 | not yet: `tools/factory.py accept <PR> --hardware` |\n\n"
            "*Built by the builder agent (tools/factory.py). CI decides; the maintainer listens.*")


def reconcile_build(n, ap, a):
    """what is already published for request n: 'done' (an open or merged PR), 'opened' (a PR made from a branch a
    crash left), or None (nothing: build). Stop when a human must look"""
    branch = f"agent/{ap['dir']}"
    prs = prs_for(FACTORY_REPO, branch)
    if any(p["state"] == "OPEN" for p in prs):
        p = next(p for p in prs if p["state"] == "OPEN")
        label(FACTORY_REPO, "issue", n, a, add=["agent-building"])
        say(FACTORY_REPO, "issue", n, f"The builder agent has a draft pull request for this: {FACTORY_REPO}#{p['number']} "
            f"(branch `{branch}`).", a, mark=BUILT_MARK.format(p["number"]))
        return "done"
    if any(p["state"] == "MERGED" for p in prs):
        return "done"
    if prs:
        raise Stop(f"{FACTORY_REPO}#{prs[0]['number']} (branch {branch}) was closed without merging")
    rsha = remote_sha(FACTORY_REPO, branch)
    if not rsha:
        return None
    t = trailers_of(clone(FACTORY_REPO), rsha)
    job = Job(f"build-{n}")
    if t.get("Factory-Spec") != ap["sha"] or t.get("Factory-Request") != f"{FACTORY_REPO}#{n}" or \
            rsha not in job.get("pushed", []):
        raise Stop(f"branch {branch} exists at {rsha[:7]} but is not this factory's build of this spec for this "
                   "request")
    open_pr(n, ap, branch, job.get("body", ""), job.get("verdict", "not recorded (the push was found, not made "
                                                                        "by this run)"), a)
    return "opened"


def open_pr(n, ap, branch, text, verdict, a, job=None):
    job = job or Job(f"build-{n}")
    k, m, step = ap.get("round", 1), ap.get("milestone", 1), step_name(ap)
    first = k == 1 and m == 1
    if a.dry_run:
        print(f"  (dry run) gh pr create -R {FACTORY_REPO} --draft --head {branch}\n" +
              "\n".join("    | " + ln for ln in pr_body(text, n, ap, verdict).splitlines()))
        return
    if not any(p["state"] == "OPEN" for p in prs_for(FACTORY_REPO, branch)):
        S.gh("pr", "create", "-R", FACTORY_REPO, "--draft", "--base", "main", "--head", branch,
             "--title", f"{ap['dir'].upper()}: " + ("new module" if first else step) + " (agent)",
             "--body", postable(pr_body(text, n, ap, verdict)))
    num = next(p["number"] for p in prs_for(FACTORY_REPO, branch) if p["state"] == "OPEN")
    job.set(phase="pr", pr=num)
    label(FACTORY_REPO, "issue", n, a, add=["agent-building"])
    say(FACTORY_REPO, "issue", n, "The builder agent has a draft pull request for this" +
        (f" ({step})" if step else "") + f": {FACTORY_REPO}#{num} (branch `{branch}`).", a,
        mark=built_mark(num, k, m))
    job.set(phase="done")


def built_mark(num, k, m):
    """the mark of a build's announcement: once per pull request, round and milestone"""
    return MILESTONE_BUILT_MARK.format(num, k, m) if m > 1 else BUILT_MARK.format(num) if k == 1 else \
        ROUND_BUILT_MARK.format(num, k)


def round_base(n, ap):
    """where round k > 1 builds: (mode, branch, pull request, start). 'stack': onto the last round's pull request,
    still open, at a head the factory pushed; 'new': a branch agent/<dir>-r<k> from main, when the last round's was
    merged. Stop otherwise"""
    k, d, m = ap["round"], ap["dir"], ap.get("milestone", 1)
    step = step_name(ap)
    start, p, j = module_head(n)
    if p:
        if p.get("isCrossRepository") is not False or p["headRefName"] != j.get("branch"):
            raise Stop(f"{FACTORY_REPO}#{p['number']} is not on the factory's own branch ({j.get('branch')})")
        pushed = set().union(*(set(x.get("pushed", [])) for _, x in request_jobs(n)))
        if p["headRefOid"] not in pushed:
            raise Stop(f"{FACTORY_REPO}#{p['number']} has commits the factory did not push (its head is "
                       f"{p['headRefOid'][:7]}): an operator decides before {step} builds on them")
        fetch_pr(FACTORY_REPO, p["number"])
        try:                                            # main merges in first (merge_main): find out before paying
            git("merge-tree", "--write-tree", "origin/main", p["headRefOid"], cwd=clone(FACTORY_REPO))
        except RuntimeError as e:
            raise Stop(f"{step}: main does not merge cleanly into {FACTORY_REPO}#{p['number']}'s branch "
                       f"({str(e)[-200:]}): an operator merges it by hand first")
        return "stack", p["headRefName"], p["number"], p["headRefOid"]
    if not j:
        raise Stop(f"{step}: no earlier round of this request has a pull request (in this Mac's records)")
    if (pr(FACTORY_REPO, j.get("pr")) or {}).get("state") != "MERGED":
        raise Stop(f"{step}: {FACTORY_REPO}#{j.get('pr')}, the last round's pull request, was closed without "
                   "merging")
    return "new", f"agent/{d}" + (f"-r{k}" if k > 1 else "") + (f"-m{m}" if m > 1 else ""), None, "origin/main"


def reconcile_round(n, ap, a, job):
    """round k > 1: 'done' if published, 'opened' if its push was made but not announced (a crash), else None"""
    if job.get("phase") == "done":
        return "done"
    c, br = job.get("commit"), job.get("branch")
    if c and br and c in job.get("pushed", []) and remote_sha(FACTORY_REPO, br) == c:
        publish_round(n, ap, a, job)
        return "opened"
    return None


def publish_round(n, ap, a, job):
    """round k > 1, pushed: a new branch gets its pull request; a stacked round is announced on the open one"""
    k, m, br = ap["round"], ap.get("milestone", 1), job.get("branch")
    if job.get("mode") != "stack":
        open_pr(n, ap, br, job.get("body"), job.get("verdict"), a, job=job)
        return
    num, step, prev = job.get("pr"), step_name(ap), before_this(ap)
    used = labels_of(pr(FACTORY_REPO, num) or {}) & ({f"fix-{i}" for i in range(1, FIX_TRIES + 1)} | REVIEW_LABELS)
    if used:                                            # new approved work: the fixer's tries and the review rounds
        label(FACTORY_REPO, "pr", num, a, remove=sorted(used))      # start again
    body = pr_body(job.get("body"), n, ap, job.get("verdict"))
    say(FACTORY_REPO, "pr", num, f"## {step[0].upper()}{step[1:]}\n\n" + body, a, mark=built_mark(num, k, m))
    edit = ["pr", "edit", str(num), "-R", FACTORY_REPO, "--body", postable(
        f"*{step[0].upper()}{step[1:]} of {FACTORY_REPO}#{n}; earlier rounds' accounts are in this pull request's "
        "comments.*\n\n" + body)]
    if a.dry_run:                                       # the description is this round's: what a reader judges
        print(f"  (dry run) gh pr edit {num} --body ({step}'s account)")
    else:
        S.gh(*edit)
    label(FACTORY_REPO, "issue", n, a, add=["agent-building"])
    say(FACTORY_REPO, "issue", n, f"{step[0].upper()}{step[1:]} is on {FACTORY_REPO}#{num} (branch `{br}`), stacked "
        f"onto {prev}'s commits.", a, mark=built_mark(num, k, m))
    job.set(phase="done")


def cfg_version(mdir):
    """module.cfg's version, or None"""
    f = mdir / "module.cfg"
    m = re.search(r"^\s*version\s*=\s*(.*?)\s*$", f.read_text(errors="replace"), re.M) if f.is_file() else None
    return m[1] if m else None


def trusted_head():
    """the trusted checkout's commit, recorded before an agent runs; Stop if it has changes"""
    head, dirty = S.trusted()
    if dirty:
        raise Stop(f"the trusted checkout ({FACTORY}) has changes, so nothing is judged with it: "
                   f"{dirty.splitlines()[0][:100]}")
    return head


def check_trusted(job):
    """before the trusted check judges: the checkout is clean and at the commit recorded before the agent ran"""
    head, dirty = S.trusted()
    if dirty or head != job.get("trusted"):
        raise Stop(f"the trusted checkout ({FACTORY}) changed after the agent started (" +
                   (f"changes: {dirty.splitlines()[0][:100]}" if dirty else
                    f"at {head[:7]}, not {(job.get('trusted') or 'unrecorded')[:7]}") +
                   "), so its check was not run and nothing was published")


def trusted_problem():
    """why nothing may start: the trusted checkout has changes (None when it is clean)"""
    head, dirty = S.trusted()
    return f"the trusted checkout ({FACTORY}) has changes: nothing runs ({dirty.splitlines()[0][:100]})" \
        if dirty else None


def operator_here():
    """a local trial's authorization: the allowlist, and gh signed in as an operator on this Mac"""
    pol = policy()
    return pol, acting(pol)


def before_this(ap):
    """what the module is as this build finds it: 'milestone 1 (voices)' or 'round 2'; None for the first build"""
    k, m, ms = ap.get("round", 1), ap.get("milestone", 1), ap.get("milestones") or []
    if m > 1:
        return f"milestone {m - 1} ({ms[m - 2]['name']})"
    return f"round {k - 1}" if k > 1 else None


def left_brief(job):
    """the findings the last milestone's review left open (its rounds used, or lifted past by an operator): the next
    milestone's builder fixes them too, or says why not"""
    left = job.get("left") or []
    return fence("left open", f"The review of {job.get('left_at')[:7]}, the last milestone's head, left these "
                 "open. Fix each as part of this milestone, or say in your summary why not:\n\n" +
                 "\n".join(f"[{f['id']}] {f['where']} ({f['severity'].replace('_', ' ')}): {f['text']}"
                            for f in left)) if left else ""


def milestone_brief(ap):
    """the planner's and the builder's view of the spec's milestones (empty for a spec without)"""
    ms, m = ap.get("milestones") or [], ap.get("milestone", 1)
    if not ms:
        return ""
    rows = "".join(f"{i}. {x['name']}: {x['what']}" + (" (built)" if i < m else " (THIS ONE)" if i == m else " (later)")
                   + ("; the maintainer listens after it" if x.get("listen") else "") + "\n"
                   for i, x in enumerate(ms, 1))
    return (f"\nThe spec's milestones, built one after another under its one approval:\n{rows}Build milestone {m} "
            f"({ms[m - 1]['name']}) only. The check holds the module to the [[accept]] criteria due by milestone {m} "
            "(spec.toml's header names it): an earlier milestone's must still pass; a later one's are not checked "
            "yet, and their work is a later run's.\n")


def make_plan(n, ap, a, job, recheck, start=None, branch=None, g=None):
    """the planner's plan for this spec: run once (twice at most), kept in the job, posted on the request. None when
    it cannot run now (the day's ceiling) or its run failed (the next tick tries again)"""
    if job.get("plan") and job.get("plan_spec") == ap["sha"]:
        return job.get("plan")
    tries = job.get("plan_tries", 0) if job.get("plan_spec") in (None, ap["sha"]) else 0
    if tries >= PLAN_TRIES:
        raise Stop(f"the planner ran {PLAN_TRIES} times for this spec without a plan")
    ok, why = budget_left("planner", g)
    if not ok:
        update_status(problem=why)
        print(f"  planner #{n}: {why}")
        return None
    d, k, m, prev = ap["dir"], ap.get("round", 1), ap.get("milestone", 1), before_this(ap)
    job.set(spec=ap["sha"], dir=d, plan_spec=ap["sha"], plan_tries=tries + 1, phase="planning", request=n,
            branch=branch or f"agent/{d}", repo=FACTORY_REPO, round=k, milestone=m)
    box = HOME / "sandbox" / f"plan-{d}"
    if prev and start and not start.startswith("origin/"):
        overlay(clone(FACTORY_REPO), start, d, box)     # a stacked round: main's rules, the PR's module
    else:
        export(clone(FACTORY_REPO), start or f"origin/{a.base}", box)
    where = (f"\nRequest: #{n}, {step_name(ap)}\nDirectory: modules/{d}/: the module as {prev} left it, with {prev}'s "
             "spec.toml and PLAN.md. Plan the changes that bring it to this spec: the spec is the whole module after "
             "this round, not only what is new\n") if prev else \
        f"\nRequest: #{n}\nDirectory: modules/{d}/ (not there yet: the builder makes it)\n"
    text, entry = agent("planner", fence("spec", ap["toml"]) + answers_fence(job) + where + milestone_brief(ap), box,
                        f"issue-{n}", dock_tree(), recheck)
    if entry["outcome"] == "held":
        job.set(phase="held")
        raise Stop(entry["why"])
    try:
        res = structured(text) if entry["outcome"] == "ok" else None
    except ValueError:
        res = None
    if res and res["status"] == "needs_input":
        job.set(plan_tries=tries)                       # a question is not a failed plan
        pause(job, "planner", res["questions"], a, "issue", n, answerers(policy(), comments_api(n)))
        return None
    if entry["outcome"] != "ok" or not text.startswith("# Plan"):
        job.set(phase="plan failed", why=entry["outcome"] if entry["outcome"] != "ok" else "no plan came back")
        print(f"  planner #{n}: no plan ({job.get('why')}; run {tries + 1} of {PLAN_TRIES})")
        return None
    if len(text) > MAX_PLAN:
        text = text[:MAX_PLAN] + f"\n\n[cut at {MAX_PLAN} characters]"
    job.set(plan=text, phase="planned")
    if not a.spec:
        say(FACTORY_REPO, "issue", n, f"{text}\n\n---\n*The planner agent's plan for the approved spec" +
            (f", {step_name(ap)}" if step_name(ap) else "") + " "
            f"(`{ap['sha'][:16]}`); the builder follows it, from `modules/{d}/PLAN.md`. It needs no approval: the spec "
            "is the decision. To stop the build, add `needs-human`.*", a,
            mark=PLAN_MARK.format(ap["sha"][:16] + (f" milestone={m}" if m > 1 else "")))
    return text


def attempt_notes(box, k, entry):
    """what attempt k leaves for the next one: how it ended, and its build/progress.md (capped, cleaned)"""
    f = box / "build" / "progress.md"
    notes = f.read_text(errors="replace")[-MAX_NOTES:] if f.is_file() and not f.is_symlink() else \
        "(it left no build/progress.md)"
    return f"Attempt {k} ended: {entry['outcome']}.\n\n" + SECRET.sub("[held back]", notes)


def do_builder(n, a):
    g = None
    if a.spec:                                          # a local trial: never published
        if not a.dry_run:
            raise SystemExit("factory: --spec only with --dry-run")
        who = authorized(operator_here)
        if not who:
            return
        toml, data = spec_block(Path(a.spec).read_text())
        ap = {"toml": toml, "data": data, "sha": sha(toml), "dir": data["module"]["dir"], "origin": f"file {a.spec}"}

        def recheck():
            return grant("local", "file", 0, "builder", ap["sha"], BUDGET_USD["builder"], operator_here()[1], stamp())
    else:
        res = authorized(authorize_build, n)
        if not res:
            bad = bad_budget(n)
            if bad:                                     # the operator's to correct, so said on the request
                stop(FACTORY_REPO, "issue", n, a, bad[0], bad[1])
            return
        g, ap = res

        def recheck():
            g2, ap2 = authorize_build(n)
            if ap2["sha"] != ap["sha"]:
                raise Denied("the approved spec changed since this build was planned")
            return g2
    d, k, branch, m = ap["dir"], ap.get("round", 1), f"agent/{ap['dir']}", 1
    if not a.spec and ap.get("milestones"):
        st = milestone_step(n, ap, g)
        if st["state"] == "done":
            return
        if st["state"] == "wait":
            print(f"  builder #{n}: {step_name(ap, st['m'])} waits: {st['why']}")
            return
        if st["state"] in ("hold", "spent"):
            post_hold(n, ap, st, a)
            return
        m = st["m"]
        if st.get("left") and not round_job(n, k, m).get("left_at"):    # kept: later ticks no longer see them
            round_job(n, k, m).set(left=st["left"], left_at=st["at"])
        if st.get("listen"):                            # (the operators' listen_stops = false): said, not stopped
            say(FACTORY_REPO, "issue", n, f"**Listen when you can:** {st['listen']}. The factory goes on to "
                f"{step_name(ap, m)} meanwhile (the operators' `listen_stops = false`); your verdict is "
                "`tools/factory.py accept <PR> --listened`, and a comment with `next-round` changes course.", a,
                mark=f"<!-- factory:listen {n} {k} {m - 1} -->")
            S.notify("FM-1 factory", f"#{n}: {st['listen']}"[:200])
        if st.get("lifted"):
            label(FACTORY_REPO, "issue", n, a, remove=["next-milestone"])
    ap = dict(ap, milestone=m)
    first = k == 1 and m == 1                           # the module's first build: a new branch and pull request
    step = step_name(ap)
    job = round_job(n, k, m) if not a.spec else Job(f"trial-{d}")
    try:
        if not a.spec and (reconcile_build(n, ap, a) if first else reconcile_round(n, ap, a, job)):
            return
        if job.get("spec") and job.get("spec") != ap["sha"]:  # a new spec (approved again): its own attempts;
            job.d = {k: job.d[k] for k in ("wip", "answers_given", "pauses", "left", "left_at") if k in job.d}
        if job.get("phase") == "awaiting-input" and not a.spec:
            if resume(job, answerers(policy(), comments_api(n)), (g or {}).get("at"), a) is None:
                return                                  # still waiting: nothing runs, nothing is spent
        wt = HOME / "wt" / (f"build-{d}" + job.id[len(f"build-{n}"):])
        resumable = job.get("phase") in ("committed", "verified") and job.get("commit") and wt.exists() and \
            git("rev-parse", "HEAD", cwd=wt, check=False).strip() == job.get("commit")
        if not resumable:
            if job.get("attempts", 0) >= BUILD_TRIES:
                raise Stop(f"the builder ran {BUILD_TRIES} times for this spec without a result")
            if first:
                mode, num, start = "first", None, f"origin/{a.base}"
            else:                                       # before the planner: a round that cannot build costs nothing
                mode, branch, num, start = round_base(n, ap)
            plan = make_plan(n, ap, a, job, recheck, start, branch, g)
            if plan is None:
                return
            ok, why = budget_left("builder", g)
            if not ok:
                update_status(problem=why)
                print(f"  builder #{n}: {why}")
                return
            job.set(spec=ap["sha"], dir=d, attempts=job.get("attempts", 0) + 1, phase="building", request=n,
                    branch=branch, repo=FACTORY_REPO, round=k, milestone=m, mode=mode, start=start, stack_pr=num)
            clone(FACTORY_REPO)
            wt = worktree(FACTORY_REPO, wt.name, start, branch if first else None)     # a later round: detached
            if mode == "stack":
                merge_main(wt, k)
            if first and (wt / "modules" / d).exists():
                raise Stop(f"modules/{d} exists on {a.base} already")
            if not first and not (wt / "modules" / d).is_dir():
                raise Stop(f"{step}: modules/{d} is not where the last round left it ({start})")
            job.set(old_version=cfg_version(wt / "modules" / d) if mode == "new" else None)
            spec_text = spec_file(ap["toml"], ap["origin"], milestones.header(ap["data"], m))
            (wt / "modules" / d).mkdir(parents=True, exist_ok=True)
            (wt / "modules" / d / "spec.toml").write_text(spec_text)
            (wt / "modules" / d / "PLAN.md").write_text(plan.rstrip() + "\n")
            git("add", f"modules/{d}/spec.toml", f"modules/{d}/PLAN.md", cwd=wt)
            trail = {"Factory-Request": f"{FACTORY_REPO}#{n}", "Factory-Spec": ap["sha"], "Factory-Role": "builder",
                     "Factory-Attempt": str(job.get("attempts")), **({"Factory-Round": str(k)} if k > 1 else {}),
                     **({"Factory-Milestone": f"{m} of {len(ap['milestones'])}"} if ap.get("milestones") else {})}
            spec_sha = commit(wt, f"{d}: " + (f"{step}: " if step else "") + "the approved spec and its plan", "",
                              trail)
            dock = dock_tree()
            box = HOME / "sandbox" / f"build-{d}"
            export(wt, spec_sha, box)
            restore_wip(box, d, job)                    # a run that stopped to ask: its work goes on
            before = manifest(box)
            job.set(trusted=trusted_head())
            earlier = job.get("notes")
            prev = before_this(ap)
            text, entry = agent("builder", fence("spec", ap["toml"]) + fence("plan", plan) + answers_fence(job) +
                                (fence("previous attempt", earlier) if earlier else "") +
                                (f"\nRequest: {FACTORY_REPO}#{n}\nDirectory: modules/{d}/ (spec.toml and PLAN.md are "
                                 "there, as the dispatcher wrote them: do not change either)\n" if first else
                                 f"\nRequest: {FACTORY_REPO}#{n}, {step}\nDirectory: modules/{d}/: the module as "
                                 f"{prev} left it, with this round's spec.toml and PLAN.md (as the dispatcher "
                                 "wrote them: do not change either). Change the module to meet this spec, which is "
                                 "the whole module after this round" +
                                 (f"; {prev} is merged, so raise `version` in module.cfg"
                                  if mode == "new" else "") + "\n") + milestone_brief(ap) + left_brief(job), box,
                                f"issue-{n}", dock, recheck, module=d)
            job.set(notes=attempt_notes(box, job.get("attempts"), entry))
            if entry["outcome"] == "held":
                job.set(phase="held")
                raise Stop(entry["why"])
            if entry["outcome"] != "ok":
                job.set(phase="failed", why=entry["outcome"])
                print(f"  builder #{n}: the run ended: {entry['outcome']} (attempt {job.get('attempts')} of "
                      f"{BUILD_TRIES})")
                return
            try:
                res = structured(text)
            except ValueError:
                res = None
            if res and res["status"] == "needs_input" and not a.spec:
                bad = inspect(box, before, d, spec_text)
                if bad:
                    job.set(phase="rejected", violations=bad)
                    raise Stop("the builder's work broke the factory's rules, so nothing was published:\n\n" +
                               "\n".join(f"- {b}" for b in bad[:20]))
                save_wip(box, d, job)
                job.set(attempts=job.get("attempts") - 1)       # a question is not a failed attempt
                pause(job, "builder", res["questions"], a, "issue", n, answerers(policy(), comments_api(n)))
                return
            bad = inspect(box, before, d, spec_text)
            if bad:
                job.set(phase="rejected", violations=bad)
                raise Stop("the builder's work broke the factory's rules, so nothing was published:\n\n" +
                           "\n".join(f"- {b}" for b in bad[:20]))
            if not import_module(box, wt, d):
                raise Stop("the builder left no module files" if first else f"{step}: the builder changed nothing")
            if job.get("mode") == "new" and cfg_version(wt / "modules" / d) == job.get("old_version"):
                raise Stop(f"{step} changes a module that is in main, but module.cfg's version is still "
                           f"{job.get('old_version')}: a released module's change needs a new version")
            title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("## ")),
                         f"{d}: " + ("new module" if first else step))
            c = commit(wt, title[:72], "Built by the builder agent; the pull request has its account.", trail)
            job.set(phase="committed", commit=c, body=text)
        if job.get("phase") != "verified":
            check_trusted(job)
            ok, report = S.verify(wt / "modules" / d, dock_tree("fm1-dock-verify"), HOME / "checks" / job.id)
            job.set(phase="verified", verdict="passes" if ok else "**fails** (see CI)", report=report[-4000:])
        verdict, branch = job.get("verdict"), job.get("branch") or branch
        print(f"  builder #{n}: check_module {verdict}")
        if a.dry_run or a.spec:
            print(f"  (dry run) git push origin {branch} (a new branch, no force); open the draft PR\n" +
                  "\n".join("    | " + ln for ln in pr_body(job.get("body"), n, ap, verdict).splitlines()))
            return
        head = git("rev-parse", "HEAD", cwd=wt).strip()
        job.set(pushed=sorted(set(job.get("pushed", [])) | {head}),     # recorded before: what the factory pushed
                **({"pr": job.get("stack_pr")} if job.get("mode") == "stack" else {}))
        git("push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)  # never forced: a stacked round fast-forwards
        job.set(phase="pushed")
        if first:
            open_pr(n, ap, branch, job.get("body"), verdict, a)
        else:
            publish_round(n, ap, a, job)
    except Stop as e:
        if a.spec:
            print(f"  trial: {e}")
            return
        stop(FACTORY_REPO, "issue", n, a, str(e), f"{job.id}-{ap['sha'][:12]}")


def own_job(p):
    """the factory's build job if pull request p (of the factory) is that job's own branch, else None"""
    job = job_for_pr(FACTORY_REPO, p["number"])
    return job if job and p.get("headRefName") == job.get("branch") else None


def round_label(r):
    """review round r's label: review-fix, review-fix-2, ..."""
    return "review-fix" if r == 1 else f"review-fix-{r}"


REVIEW_LABELS = {round_label(r) for r in range(1, REVIEW_ROUNDS + 1)}


def rounds_used(p):
    """how many of pull request p's review rounds (this round or milestone) are used: their labels"""
    return len(labels_of(p) & REVIEW_LABELS)


def must_fix(rj):
    return [f for f in rj.get("findings") or [] if f.get("severity") == "must_fix"]


def actionable(rj):
    """a posted review that starts the review round: a must fix, a should fix, or a question to ask"""
    return bool(rj.get("posted") and (rj.get("questions") or
                any(f["severity"] in ("must_fix", "should_fix") for f in rj.get("findings") or [])))


def review_fix_due(p):
    """pull request p's review at its head starts (or goes on with) a review round: (review job, round job), else
    None. The first takes any finding to fix or question; a later one (up to REVIEW_ROUNDS) only a must fix still
    open after the last. Each is counted by its label, added before anything is asked or run"""
    sha0 = p["headRefOid"]
    rj = Job(f"review-{p['number']}-{sha0[:12]}")
    if not actionable(rj):
        return None
    fj = Job(f"rfix-{p['number']}-{sha0[:12]}")
    if fj.get("phase") in RFIX_DONE:
        return None
    if fj.get("claimed"):
        return rj, fj
    used = rounds_used(p)
    if used >= REVIEW_ROUNDS or (used and not must_fix(rj)):
        return None                                     # the rounds are used, or what is left is no must fix
    return rj, fj


def find_fixer(st):
    out = []
    for p in st["agent_prs"]:
        if "needs-human" in labels_of(p) or not job_for_pr(FACTORY_REPO, p["number"]):
            continue
        run = check_run(FACTORY_REPO, p["headRefName"], p["headRefOid"])
        if not run or run[0] != "completed":
            continue
        due = run[1] == "failure" or (run[1] == "success" and own_job(p) and review_fix_due(p))
        if due and authorized(authorize_pr, FACTORY_REPO, p["number"], "fixer"):
            out.append(p["number"])
    return out[:1]


def do_fixer(n, a):
    """the fixer on factory pull request n: CI red at its head (up to FIX_TRIES runs), or its review's findings and
    the answers to its questions (one round per pull request)"""
    g0 = authorized(authorize_pr, FACTORY_REPO, n, "fixer")
    if not g0:
        return
    p = pr(FACTORY_REPO, n)
    req = (job_for_pr(FACTORY_REPO, n) or Job("none")).get("request")
    sha0, branch = p["headRefOid"], p["headRefName"]

    def recheck():
        g = authorize_pr(FACTORY_REPO, n, "fixer")
        if g["content"] != sha0:
            raise Denied(f"{FACTORY_REPO}#{n} moved from {sha0[:7]} to {g['content'][:7]}")
        return g
    bj = job_for_pr(FACTORY_REPO, n)
    d = (bj.get("dir") if bj else None) or branch.split("/", 1)[1]      # a later round's branch: agent/<dir>-r<k>
    who = answerers(policy(), comments_api(req) if req else [])
    run = check_run(FACTORY_REPO, branch, sha0)
    due = run and run[1] == "success" and own_job(p) and review_fix_due(p)
    if due:
        do_review_fix(n, a, p, g0, recheck, d, req, who, *due)
        return
    job = Job(f"fix-{n}-{sha0[:12]}")
    if job.get("phase") == "pushed":
        return                                          # fixed already; CI runs on the new commit
    if job.get("phase") == "awaiting-input" and resume(job, who, g0.get("at"), a) is None:
        return                                          # still waiting: nothing runs, nothing is spent
    try:
        if not run or run[1] != "failure":
            return
        tries = sum(f"fix-{i}" in labels_of(p) for i in range(1, FIX_TRIES + 1))
        if not job.get("claimed"):
            if tries >= FIX_TRIES:
                raise Stop(f"CI is still red after {FIX_TRIES} fixer runs")
            ok, why = budget_left("fixer", g0)
            if not ok:
                update_status(problem=why)
                print(f"  fixer #{n}: {why}")
                return
            label(FACTORY_REPO, "pr", n, a, add=[f"fix-{tries + 1}"])     # counted before it runs: a crash counts
            job.set(claimed=tries + 1, phase="claimed")
        if fetch_pr(FACTORY_REPO, n) != sha0:
            return                                      # the PR moved meanwhile: next tick looks again
        failed = S.gh("run", "view", str(run[2]), "-R", FACTORY_REPO, "--log-failed", check=False)
        report = "\n".join(ln.split("\t", 2)[-1] for ln in failed.splitlines() if "FAIL" in ln or "ready" in ln)[-6000:]
        fix_attempt(n, a, job, p, d, req, who, recheck,
                    brief=fence("report", report or "(no FAIL lines in the CI log: run the check)"),
                    subject=f"{d}: the fixer's change for CI at {sha0[:7]}", attempt=str(job.get("claimed")),
                    footer=f"Fixer run {job.get('claimed')} of {FIX_TRIES}, on {sha0[:7]}", stuck_human=True)
    except Stop as e:
        stop(FACTORY_REPO, "pr", n, a, str(e), f"fix-{n}-{sha0[:12]}")


def do_review_fix(n, a, p, g0, recheck, d, req, who, rj, job):
    """the review round: the reviewer's questions go to the answerers first (nothing runs while one is open), then
    one fixer run takes the must-fix and should-fix findings and the answers. Once per pull request"""
    sha0 = p["headRefOid"]
    try:
        if not job.get("claimed"):
            ok, why = budget_left("fixer", g0)
            if not ok:
                update_status(problem=why)
                print(f"  fixer #{n}: {why}")
                return
            r = rounds_used(p) + 1
            label(FACTORY_REPO, "pr", n, a, add=[round_label(r)])        # counted before anything is asked or run
            job.set(claimed=True, phase="claimed", request=req, pr=n, sha=sha0, review=rj.id, round=r)
        r = job.get("round", 1)
        if job.get("phase") == "claimed" and rj.get("questions") and r == 1:     # a later round asks nothing
            job.set(questions=rj.get("questions"), pauses=1, asked_role="reviewer")
            ask(job, "pr", n, rj.get("questions"), 1, who, "**The reviewer asks** (from its review above). The "
                "fixer agent takes the review's findings once these are answered; nothing runs until then.", a)
            job.set(phase="awaiting-input")             # after the post: a crash in between asks again (once: a mark)
            return
        if job.get("phase") == "awaiting-input" and resume(job, who, g0.get("at"), a) is None:
            return
        if fetch_pr(FACTORY_REPO, n) != sha0:
            return
        fixes = [f for f in rj.get("findings") or [] if f["severity"] in ("must_fix", "should_fix")]
        again = (f" This is review round {r} of {REVIEW_ROUNDS}: the must fix below was still open after the last "
                 "round's fixer run. The answers given in the last round are in the operators' comments."
                 if r > 1 else "")
        brief = fence("review", f"The reviewer's findings on {sha0[:7]} (CI green there). Fix each must fix and "
                      "should fix, or say why not; the questions' answers, if any, are between <answers> tags." +
                      again + "\n\n" +
                      ("\n".join(f"[{f['id']}] {f['where']} ({f['severity'].replace('_', ' ')}): {f['text']}"
                                 for f in fixes) or "(none to fix: only the answers)"))
        job.set(ran=True)
        fix_attempt(n, a, job, p, d, req, who, recheck, brief=brief,
                    subject=f"{d}: the fixer's change for the review of {sha0[:7]}", attempt="review",
                    footer=f"Review round {r} of {REVIEW_ROUNDS}: its fixer run, on {sha0[:7]} (the commit reviewed)",
                    stuck_human=False)
    except Stop as e:
        stop(FACTORY_REPO, "pr", n, a, str(e), f"rfix-{n}-{sha0[:12]}")


def fix_attempt(n, a, job, p, d, req, who, recheck, brief, subject, attempt, footer, stuck_human):
    """one fixer run on pull request n at its head, in a sandbox of its own; its work inspected, committed, checked
    again here and pushed (a fast-forward). stuck_human: no change from it is needs-human"""
    sha0, branch = p["headRefOid"], p["headRefName"]
    wt = HOME / "wt" / f"fix-{d}"
    if job.get("phase") == "committed" and wt.exists() and \
            git("rev-parse", "HEAD", cwd=wt, check=False).strip() == job.get("commit"):
        publish_fix(n, a, job, wt, branch, sha0, d, footer)  # a crash before the push: push what was built and checked
        return
    wt = worktree(FACTORY_REPO, f"fix-{d}", sha0, f"fix/{d}")
    spec = wt / "modules" / d / "spec.toml"
    spec_text = spec.read_text() if spec.is_file() and not spec.is_symlink() else None
    dock = dock_tree()
    box = HOME / "sandbox" / f"fix-{d}"
    before = export(wt, sha0, box)
    job.set(trusted=trusted_head())
    ops = policy()["operators"]
    comments = "\n\n".join(f"--- {c['author']['login']} (operator):\n{c['body']}"
                           for c in p["comments"] if c["author"]["login"] in ops)    # others' are not input
    text, entry = agent("fixer", brief + fence("spec", spec_text or "") + fence("comments", comments) +
                        answers_fence(job) + f"\nDirectory: modules/{d}/\n", box, f"pr-{n}", dock, recheck, module=d)
    if entry["outcome"] == "held":
        job.set(phase="held")
        raise Stop(entry["why"])
    if entry["outcome"] != "ok":
        job.set(phase="failed", why=entry["outcome"])
        return
    try:
        res = structured(text)
    except ValueError:
        res = None
    if res and res["status"] == "needs_input":
        job.set(request=req)
        pause(job, "fixer", res["questions"], a, "pr", n, who)
        return
    bad = inspect(box, before, d, spec_text)
    if bad:
        job.set(phase="rejected", violations=bad)
        raise Stop("the fixer's work broke the factory's rules, so nothing was published:\n\n" +
                   "\n".join(f"- {b}" for b in bad[:20]))
    text, account = split_account(text)
    if not import_module(box, wt, d):
        if account:
            rewrite_account(n, account, a)
            text += "\n\n*The pull request's description is rewritten from this run's account.*"
        elif stuck_human:
            label(FACTORY_REPO, "pr", n, a, add=["needs-human"])
        say(FACTORY_REPO, "pr", n, (text or "The fixer agent changed nothing.") + f"\n\n---\n*{footer}: no change "
            "to the module.*", a, mark=FIX_MARK.format(sha0))
        job.set(phase="no change")
        return
    trail = dict(trailers_of(wt, sha0), **{"Factory-Role": "fixer", "Factory-Attempt": attempt})
    c = commit(wt, subject, "", trail)
    check_trusted(job)
    ok, _ = S.verify(wt / "modules" / d, dock_tree("fm1-dock-verify"), HOME / "checks" / job.id)
    job.set(phase="committed", commit=c, verdict="passes" if ok else "fails", body=text, account=account)
    publish_fix(n, a, job, wt, branch, sha0, d, footer)


ACCOUNT_HEAD = "## The pull request's account"


def split_account(text):
    """(the fixer's comment, its new account for the pull request's description or None): the account is what
    follows a line ACCOUNT_HEAD, to the end"""
    lines = (text or "").split("\n")
    i = next((i for i, ln in enumerate(lines) if ln.strip() == ACCOUNT_HEAD), None)
    if i is None:
        return text, None
    account = "\n".join(lines[i + 1:]).strip()
    return "\n".join(lines[:i]).rstrip(), account or None


def rewrite_account(n, account, a):
    """pull request n's description with its account (the agent's part, above the dispatcher's table) replaced;
    the table and a later milestone's first line stay the dispatcher's"""
    body = (pr(FACTORY_REPO, n) or {}).get("body") or ""
    cut = body.rfind("\n\n---\n| | |")
    table = body[cut:] if cut >= 0 else ""
    first = body.split("\n\n", 1)[0]
    head = first + "\n\n" if first.startswith("*") and "earlier rounds' accounts" in first else ""  # publish_round's
    new = head + account.strip() + table
    if a.dry_run:
        print(f"  (dry run) gh pr edit {n} --body (the fixer's account)")
        return
    S.gh("pr", "edit", str(n), "-R", FACTORY_REPO, "--body", postable(new))


def publish_fix(n, a, job, wt, branch, sha0, d, footer):
    c = job.get("commit")
    if a.dry_run:
        print(f"  (dry run) git push origin {c[:7]}:{branch} (a fast-forward of {sha0[:7]})")
        return
    build = job_for_pr(FACTORY_REPO, n)
    if build:
        build.set(pushed=sorted(set(build.get("pushed", [])) | {c}))         # recorded before: the factory's commit
    git("push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)          # fast-forward only: never overwrites
    job.set(phase="pushed")
    if job.get("account"):
        rewrite_account(n, job.get("account"), a)
    say(FACTORY_REPO, "pr", n, (job.get("body") or "The fixer agent gave no account.") +
        f"\n\n---\n*{footer}; this Mac's check {job.get('verdict')} at {c[:7]}.*", a, mark=FIX_MARK.format(c))


def find_reviewer(st):
    out, failed = [], []
    for repo in (FACTORY_REPO,):                        # the factory's pull requests only: never fm1-dock's
        try:
            prs = ghj("pr", "list", "-R", repo, "--state", "open", "-L", "30",
                      "--json", "number,headRefName,headRefOid,files,comments") or []
            for p in prs:
                if not any(f["path"].startswith("modules/") for f in p.get("files", [])):
                    continue
                if any(REVIEW_MARK.format(p["headRefOid"]) in c["body"] for c in p.get("comments", [])):
                    continue
                run = check_run(repo, p["headRefName"], p["headRefOid"])
                if run and run[0] == "completed" and run[1] == "success" and \
                        authorized(authorize_pr, repo, p["number"], "reviewer"):
                    out.append((repo, p["number"]))
        except Exception as e:                          # noqa: BLE001: shown as the status's problem
            failed.append(f"{repo}: {type(e).__name__}: {str(e)[:120]}")
            print(f"  reviewer: {failed[-1]}")
    if failed:
        update_status(problem=f"reviewer {stamp()}: " + "; ".join(failed))
    return out[:1]


def review_of(text):
    """the reviewer's result, checked: {checked, findings [{id, where, severity, text}], questions (its first
    MAX_QUESTIONS question findings, as clarification questions)}; None if the text is not JSON; ValueError if it
    is JSON but not a review"""
    raw = (text or "").strip()
    if raw.startswith("```json"):
        raw = raw[len("```json"):].lstrip()
    if not raw.startswith("{"):
        return None
    try:
        d = json.JSONDecoder().raw_decode(raw)[0]
    except json.JSONDecodeError as e:
        raise ValueError(f"the review is not JSON: {e}")
    fs = d.get("findings") if isinstance(d, dict) else None
    if not isinstance(fs, list) or len(fs) > MAX_FINDINGS:
        raise ValueError(f"a review has findings: a list of at most {MAX_FINDINGS}")
    out, qs, seen = [], [], set()
    for i, f in enumerate(fs, 1):
        if not isinstance(f, dict) or f.get("severity") not in SEVERITY or \
                not isinstance(f.get("text"), str) or not f["text"].strip():
            raise ValueError(f"finding {i}: severity ({', '.join(SEVERITY)}) and text")
        fid = f.get("id") if isinstance(f.get("id"), str) and QID.match(f["id"]) else f"f{i}"
        while fid in seen:
            fid = f"{fid[:20]}-{i}"
        seen.add(fid)
        out.append({"id": fid, "where": str(f.get("where") or "")[:200], "severity": f["severity"],
                    "text": f["text"].strip()[:2000]})
        if f["severity"] == "question" and len(qs) < MAX_QUESTIONS:
            qs.append({"id": fid, "question": (f"`{out[-1]['where']}`: " if out[-1]["where"] else "") + out[-1]["text"],
                       "why": f.get("why"), "choices": f.get("choices"), "default": f.get("default"),
                       "changes_spec": f.get("changes_spec")})
    return {"checked": str(d.get("checked") or "")[:3000], "findings": out,
            "questions": check_questions(qs) if qs else []}


def review_text(r, after):
    """the posted review, written by the dispatcher from the reviewer's checked JSON; after: what happens next"""
    fs = r["findings"]
    fix = [f for f in fs if f["severity"] != "question"]
    verdict = "no findings" if not fs else "findings to fix" if fix else "needs the maintainer's decision"
    lines = ["## Review", f"**Verdict:** {verdict}", ""]
    if r["checked"]:
        lines += [f"**Checked:** {r['checked']}", ""]
    lines += [f"{i}. `{f['where'] or '(the module)'}` **{SEVERITY[f['severity']]}** `{f['id']}`: {f['text']}"
              for i, f in enumerate(fs, 1)] or ["No findings."]
    if after:
        lines += ["", after]
    return no_ping("\n".join(lines))


def drop_stale_rounds(n, sha0, a):
    """a review round of pull request n still waiting on an older commit: it ends (stale), and if no fixer ran in
    it, the round is given back (its label goes) for the review of the new head"""
    for f in sorted((HOME / "jobs").glob(f"rfix-{n}-*.json")):
        j = Job(f.stem)
        if f.stem == f"rfix-{n}-{sha0[:12]}" or j.get("phase") in RFIX_DONE:
            continue
        j.set(phase="stale")
        waiting(j.id)
        mine = round_label(j.get("round", 1))
        if not j.get("ran") and mine in labels_of(pr(FACTORY_REPO, n) or {}):
            label(FACTORY_REPO, "pr", n, a, remove=[mine])
        req = j.get("request")
        if req and "awaiting-input" in labels_of(issue(req) or {}) and not any(
                Job(x.stem).get("phase") == "awaiting-input" and Job(x.stem).get("request") == req
                for x in (HOME / "jobs").glob("*.json")):
            label(FACTORY_REPO, "issue", req, a, remove=["awaiting-input"])


def do_reviewer(item, a):
    repo, n = item
    g0 = authorized(authorize_pr, repo, n, "reviewer")
    if not g0:
        return
    p = pr(repo, n)

    def recheck():
        g = authorize_pr(repo, n, "reviewer")
        if g["content"] != p["headRefOid"]:
            raise Denied(f"{repo}#{n} moved from {p['headRefOid'][:7]} to {g['content'][:7]}")
        return g
    sha0 = fetch_pr(repo, n)
    if sha0 != p["headRefOid"]:
        return                                          # moved since it was read: next tick
    run = check_run(repo, p["headRefName"], sha0)
    if not run or run[1] != "success":
        return
    ok, why = budget_left("reviewer", g0)
    if not ok:
        update_status(problem=why)
        return
    base = clone(repo)
    mb = git("merge-base", f"origin/{p['baseRefName']}", sha0, cwd=base).strip()
    diff = git("diff", mb, sha0, cwd=base)
    if len(diff) > 150_000:
        diff = diff[:150_000] + "\n[... the diff goes on: read the files in the tree]"
    box = HOME / "sandbox" / f"review-{repo.split('/')[1]}-{n}"     # the pull request's tree: read, never run from
    export(base, sha0, box)
    for root, ds, _ in os.walk(box):                    # an added directory's .claude/ would load its skills, agents,
        for x in [x for x in ds if x == ".claude"]:     # commands and plugins: the diff shows them, the tree does not
            remove_tree(Path(root) / x)
        ds[:] = [x for x in ds if x != ".claude"]
    home = HOME / "sandbox" / "review-main"             # the working directory: fm1-dock-mf's main, so the run's
    export(clone(FACTORY_REPO), "origin/main", home)    # CLAUDE.md and project settings are the factory's own
    dirs = sorted({f["path"].split("/")[1] for f in p["files"] if f["path"].startswith("modules/")})
    specs = "".join(fence("spec", (box / "modules" / d / "spec.toml").read_text())
                    for d in dirs if (box / "modules" / d / "spec.toml").is_file())
    trusted = f"{sys.executable} {FACTORY}/tools"
    runs = "".join(f"- `{trusted}/check_module.py {box}/modules/{d} --out build/review/check`\n"
                   f"- `{trusted}/hbsim.py {box}/modules/{d} {box}/modules/{d}/sim/<script> "
                   f"--out build/review/hbsim/<script>`\n" for d in dirs)
    text, entry = agent("reviewer", f"Pull request: {repo}#{n} at {sha0}; its tree is at {box} (read it there; "
                        "its .claude/ directories are left out, the diff shows them).\n\nThe module's check and "
                        "harness, on the pull request's tree, exactly so:\n" + runs + "\n"
                        + fence("description", f"#{n}: {p['title']}\n\n{p['body']}") + fence("diff", diff) + specs,
                        home, f"{repo.split('/')[1]}-pr-{n}", dock_tree(), recheck, read=[box])
    key = f"review-{sha0[:12]}"
    if entry["outcome"] == "held":
        stop(repo, "pr", n, a, entry["why"], key)
        return
    if entry["outcome"] != "ok":
        return
    foot = f"\n\n---\n*The reviewer agent of the module factory ({FACTORY_REPO}), on {sha0[:7]} exactly (CI green " \
           "there): a second read, not a decision.*"
    try:
        r = review_of(text)
    except (ValueError, TypeError) as e:
        update_status(problem=f"reviewer on #{n}: {str(e)[:160]} ({stamp()})")
        print(f"  reviewer #{n}: {e}")
        return                                          # nothing posted, nothing started: the run's log has it
    if r is None:                                       # a review in plain Markdown: posted, it starts nothing
        if text.startswith("## Review"):
            say(repo, "pr", n, text + foot, a, mark=REVIEW_MARK.format(sha0))
        return
    rj = Job(f"review-{n}-{sha0[:12]}")
    rj.set(pr=n, sha=sha0, findings=r["findings"], questions=r["questions"], checked=r["checked"])
    after = ""
    if own_job(p):
        drop_stale_rounds(n, sha0, a)
    if own_job(p) and actionable(dict(rj.d, posted=True)):
        used, claimed = rounds_used(pr(repo, n)), Job(f"rfix-{n}-{sha0[:12]}").get("claimed")
        if used >= REVIEW_ROUNDS and not claimed:
            after = f"**This pull request's {REVIEW_ROUNDS} review rounds are used:** what is left here is the " \
                    "maintainer's."
        elif used and not claimed and not must_fix(r):
            after = "**No must fix is left:** a later review round is only for one, so what is left here is the " \
                    "maintainer's."
        elif used and not claimed:
            after = (f"**Review round {used + 1} of {REVIEW_ROUNDS} starts:** a must fix is still open, so the fixer "
                     "agent takes the must-fix and should-fix findings again (questions are the maintainer's now).")
        else:
            first = "the questions are asked below first, then " if r["questions"] else ""
            after = (f"**The review round starts:** {first}the fixer agent takes the must-fix and should-fix findings "
                     f"(and again, up to {REVIEW_ROUNDS} rounds, while a must fix is still open after one).")
            if len([f for f in r["findings"] if f["severity"] == "question"]) > len(r["questions"]):
                after += f" Questions after the first {MAX_QUESTIONS} are for the maintainer."
    say(repo, "pr", n, review_text(r, after) + foot, a, mark=REVIEW_MARK.format(sha0))
    rj.set(posted=True)


ROLES = {"triage": (find_triage, do_triage), "reviewer": (find_reviewer, do_reviewer),
         "fixer": (find_fixer, do_fixer), "builder": (find_builder, do_builder)}


# ---- the maintainer's verdict, bound to a commit

def do_accept(n, a):
    """commit statuses factory/listened and factory/hardware on PR n's head: GitHub keeps them on that commit only,
    so a new push clears them; only on a commit whose automated check passed"""
    if not (a.listened or a.hardware):
        raise SystemExit("factory: accept N --listened and/or --hardware")
    if not authorized(operator_here):
        raise SystemExit("factory: only an operator records a verdict")
    p = pr(FACTORY_REPO, n)
    sha0 = p["headRefOid"]
    run = check_run(FACTORY_REPO, p["headRefName"], sha0)
    if not run or run[1] != "success":
        raise SystemExit(f"factory: the check is not green on {sha0[:7]}: accept a commit the check passed")
    for ctx, on in (("factory/listened", a.listened), ("factory/hardware", a.hardware)):
        if not on:
            continue
        desc = (a.note or ("listened to by the maintainer" if ctx.endswith("listened") else
                           "played on an FM-1 by the maintainer"))[:140]
        args = ["api", f"repos/{FACTORY_REPO}/statuses/{sha0}", "-f", "state=success", "-f", f"context={ctx}",
                "-f", f"description={desc}"]
        if a.dry_run:
            print(f"  (dry run) gh {' '.join(args)}")
        else:
            S.gh(*args)
        ledger({"phase": "accept", "run": f"accept-{n}-{sha0[:12]}", "pr": n, "sha": sha0, "context": ctx,
                "note": desc})
        print(f"{ctx}: {FACTORY_REPO}#{n} at {sha0[:7]}")


def do_authorize(n, a, revoke=False):
    """an operator's grant (or its revocation) for role on pull request N's current head commit: the commit status
    factory/authorize-ROLE, set by the signed-in operator. GitHub records who set it and keeps it on that commit only:
    a new commit needs a new grant. Revoking sets it to 'error'"""
    if a.role_opt not in ("reviewer", "fixer"):
        raise SystemExit("factory: authorize N --role reviewer|fixer [--budget USD]")
    pol = authorized(operator_here)
    if not pol:
        raise SystemExit("factory: only an operator authorizes")
    repo = FACTORY_REPO
    if repo not in pol[0]["repos"]:
        raise SystemExit(f"factory: {repo} is not in the allowlist's repos")
    if a.role_opt == "fixer" and not job_for_pr(repo, n):
        raise SystemExit("factory: the fixer works on the factory's own jobs only (this Mac has no job for that PR)")
    sha0 = pr(repo, n)["headRefOid"]
    budget = min(a.budget or BUDGET_USD[a.role_opt], pol[0]["job_usd"])
    desc = f"revoked by {pol[1]}" if revoke else f"{a.role_opt} may run, budget ${budget:.2f}, by {pol[1]}"
    args = ["api", f"repos/{repo}/statuses/{sha0}", "-f", f"state={'error' if revoke else 'success'}",
            "-f", f"context={AUTH.format(a.role_opt)}", "-f", f"description={desc}"]
    if a.dry_run:
        print(f"  (dry run) gh {' '.join(args)}")
    else:
        S.gh(*args)
    ledger({"phase": "revoke" if revoke else "authorize", "run": f"{repo}#{n}@{sha0[:12]}:{a.role_opt}", "repo": repo,
            "pr": n, "sha": sha0, "role": a.role_opt, "by": pol[1], "budget": budget})
    print(f"{AUTH.format(a.role_opt)} {'revoked' if revoke else 'granted'}: {repo}#{n} at {sha0[:7]}")


# ---- open, close, status, tick

def plist():
    tools = [S.which(t) for t in ("gh", "claude", "docker")] + [sys.executable]
    missing = [t for t, w in zip(("gh", "claude", "docker"), tools) if not w]
    if missing:
        raise SystemExit(f"factory: not on PATH: {', '.join(missing)}")
    path = ":".join(dict.fromkeys([*(str(Path(w).parent) for w in tools), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    env = {"PATH": path, **{k: os.environ[k] for k in ("JIELI_TOOLCHAIN", "FM1_LIVE", "FACTORY_MODEL",
                                                       "FACTORY_DAILY_USD", "FACTORY_HOME") if os.environ.get(k)}}
    x = lambda v: v.replace("&", "&amp;").replace("<", "&lt;")
    log = HOME / "logs" / "tick.log"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- written by tools/factory.py open; removed by tools/factory.py close -->
<plist version="1.0">
<dict>
  <key>Label</key><string>{JOB}</string>
  <key>ProgramArguments</key>
  <array><string>{x(sys.executable)}</string><string>{x(str(FACTORY / "tools" / "factory.py"))}</string><string>tick</string></array>
  <key>EnvironmentVariables</key>
  <dict>
{chr(10).join(f"    <key>{k}</key><string>{x(v)}</string>" for k, v in env.items())}
  </dict>
  <key>StartInterval</key><integer>{TICK_S}</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{x(str(log))}</string>
  <key>StandardErrorPath</key><string>{x(str(log))}</string>
</dict>
</plist>
"""


def plist_path():
    return S.launch_agents / f"{JOB}.plist"


def loaded():
    return S.launchctl("print", f"gui/{os.getuid()}/{JOB}") == 0


def unload():
    if loaded():
        S.launchctl("bootout", f"gui/{os.getuid()}/{JOB}")
    plist_path().unlink(missing_ok=True)


def do_open(a):
    (HOME / "logs").mkdir(parents=True, exist_ok=True)
    update_status(open=True, since=stamp(), problem=None)
    if not loaded():
        write_atomic(plist_path(), plist())
        if S.launchctl("bootstrap", f"gui/{os.getuid()}", str(plist_path())):
            update_status(open=False, problem=f"launchctl bootstrap failed ({stamp()})")
            publish_status()
            raise SystemExit("factory: launchctl bootstrap failed")
    publish_status()
    S.notify("open", f"a tick every {TICK_S // 60} minutes")
    print(f"factory open: a tick now, then every {TICK_S // 60} minutes; log {HOME / 'logs' / 'tick.log'}")


def do_close(a):
    """no new work from now. A run under way finishes, then its tick unloads the job (--now: unload at once, which
    ends the run: launchd stops the job's whole process group; the job resumes at the next open)"""
    st = update_status(open=False, since=stamp())
    running = busy_elsewhere()
    if a.now or not running:
        unload()
        w = st.get("working") or {}
        if running and w.get("pid") and w["pid"] != os.getpid() and pid_alive(w["pid"]):
            try:
                os.kill(w["pid"], signal.SIGTERM)       # a run started by hand: it stops its agent and ends
            except ProcessLookupError:
                pass
        if running:
            update_status(working=None, problem=f"close --now ended {(st.get('working') or {}).get('what', 'a run')}"
                                                f" ({stamp()}); it resumes at the next open")
    publish_status()
    S.notify("closed" if not running or a.now else "closing", "no new work")
    print("factory closed" + (": the run under way finishes, then the job is unloaded" if running and not a.now
                              else ""))


def do_status(a):
    st = read_status()
    state, fresh = state_of(st)
    print(f"factory {state.upper()} (launchd job {JOB} {'loaded' if loaded() else 'not loaded'}; "
          f"the lock {'held' if busy_elsewhere() else 'free'})")
    w = st.get("working")
    print(f"  working on: {w['what'] + ' since ' + w['since'] if w else 'nothing'}")
    for k in ("last_tick", "since", "open_prs", "problem", "status_error"):
        print(f"  {k}: {st.get(k) or '–'}")
    print(f"  fresh until: {stamp(fresh) if fresh else '–'}")
    print(f"  spent today: ${spent_today():.2f} of ${daily_limit():.2f}")
    if st.get("open") and not loaded():
        print("  (open, but the launchd job is not loaded: run open again)")


def work_state():
    prs = agent_prs()
    return {"agent_prs": prs, "open_agent_prs": len(prs)}


def name_of(x):
    return f"{x[0]}#{x[1]}" if isinstance(x, tuple) else f"#{x}"


def do_tick(a, plan=False):
    lock = Locked("lock", wait=False)
    if not lock.got:
        print("factory: a tick or a run is under way")
        return
    try:
        if not plan and not read_status().get("open"):
            print("factory: closed")
            return
        if not authorized(operator_here):               # no allowlist, or gh is not an operator: nothing at all
            update_status(problem=f"tick {stamp()}: no valid operator authorization: nothing runs")
            publish_status()
            return
        why = None if plan else trusted_problem()
        if why:
            print(f"factory: {why}")
            update_status(problem=f"tick {stamp()}: {why}")
            publish_status()
            return
        problems = []
        try:
            st = work_state()
            update_status(open_prs=st["open_agent_prs"])
            print(f"{FACTORY_REPO}: {st['open_agent_prs']} agent pull requests open (at most {MAX_OPEN})")
            for role in [r for r in a.roles.split(",") if r]:
                if not plan and not read_status().get("open"):
                    break                               # closed meanwhile: nothing new starts
                find, do = ROLES[role]
                try:
                    todo = find(st)
                    print(f"{role}: {', '.join(name_of(x) for x in todo) if todo else 'nothing to do'}")
                    if todo and not plan:
                        do(todo[0], a)
                except Exception as e:                  # noqa: BLE001: one role failing does not stop the others
                    problems.append(f"{role}: {type(e).__name__}: {str(e)[:160]}")
                    traceback.print_exc()
        except Exception as e:                          # noqa: BLE001
            problems.append(f"{type(e).__name__}: {str(e)[:160]}")
            traceback.print_exc()
        if not plan:
            t = S.now()
            update_status(last_tick=stamp(t), last_tick_iso=t.isoformat(),
                          **({"problem": f"tick {stamp(t)}: " + "; ".join(problems)} if problems else {}))
            publish_status()
    finally:
        closed = not read_status().get("open")
        lock.close()
        if closed and not plan and loaded():
            unload()                                    # closed during the run: last, as it may end this process


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("plan", "tick", "run", "accept", "authorize", "revoke", "labels", "ledger", "jobs",
                                    "open", "close", "status"))
    ap.add_argument("role", nargs="?")
    ap.add_argument("n", nargs="?", type=int)
    ap.add_argument("--base", default="main")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--spec")
    ap.add_argument("--roles", default="triage,reviewer,fixer,builder")
    ap.add_argument("--now", action="store_true", help="close: unload at once (ends a run under way)")
    ap.add_argument("--listened", action="store_true")
    ap.add_argument("--hardware", action="store_true")
    ap.add_argument("--note")
    ap.add_argument("--role", dest="role_opt", help="authorize/revoke: reviewer or fixer")
    ap.add_argument("--budget", type=float, help="authorize: the grant's budget in USD (capped by the allowlist)")
    a = ap.parse_args(argv)
    if a.dry_run:
        os.environ["FACTORY_DRY_STATUS"] = "1"
    if a.cmd in ("open", "close", "status"):
        return {"open": do_open, "close": do_close, "status": do_status}[a.cmd](a)
    if a.cmd == "labels":
        for name, (color, desc) in LABELS.items():
            S.gh("label", "create", name, "-R", FACTORY_REPO, "--color", color, "--description", desc, "--force")
            print(f"label {name} on {FACTORY_REPO}")
        return
    if a.cmd == "ledger":
        rows = [r for r in ledger_rows() if r.get("phase", "end") == "end"]
        for r in rows:
            print(f"{r['at']}  {r['role']:<8} {r['item']:<18} ${r.get('cost_usd') or 0:6.2f}  {r.get('turns') or 0:>3} "
                  f"turns  {r.get('outcome', '')}")
        print(f"{len(rows)} runs, ${sum(r.get('cost_usd') or 0 for r in rows):.2f}; today ${spent_today():.2f} of "
              f"${daily_limit():.2f}")
        return
    if a.cmd == "jobs":
        for f in sorted((HOME / "jobs").glob("*.json")):
            d = json.loads(f.read_text())
            print(f"{f.stem:<28} {d.get('phase', ''):<10} attempts {d.get('attempts', d.get('claimed', '–'))}  "
                  f"{d.get('updated', '')}")
        return
    if a.cmd in ("authorize", "revoke"):
        if a.role is None or not a.role.isdigit():
            raise SystemExit(f"factory: {a.cmd} N --role reviewer|fixer")
        return do_authorize(int(a.role), a, revoke=a.cmd == "revoke")
    if a.cmd == "accept":
        if a.role is None or not a.role.isdigit():
            raise SystemExit("factory: accept N --listened|--hardware")
        return do_accept(int(a.role), a)
    if a.cmd in ("plan", "tick"):
        return do_tick(a, plan=a.cmd == "plan")
    if a.role not in ROLES or a.n is None:
        raise SystemExit("factory: run ROLE N")
    why = trusted_problem()
    if why:
        raise SystemExit(f"factory: {why}")
    with Locked("lock", wait=False) as lock:
        if not lock.got:
            raise SystemExit("factory: a tick or a run is under way")
        item = (FACTORY_REPO, a.n) if a.role == "reviewer" else a.n
        ROLES[a.role][1](item, a)


if __name__ == "__main__":
    main()
