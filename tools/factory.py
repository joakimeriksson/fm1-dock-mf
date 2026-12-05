#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""The module factory's dispatcher: finds work on GitHub, runs the agent for it (headless Claude Code on this Mac),
and does what comes out. The agents never talk to GitHub: this script reads the issues and pull requests, posts the
comments, pushes branches (only ever agent/*), opens draft pull requests and sets the labels (agents/README.md).

Two repositories: requests for modules are issues on fm1-dock (DOCK_REPO); modules are built and ported here, in the
factory (FACTORY_REPO): the builder's and the fixer's branches and pull requests are this repository's. The reviewer
reads module pull requests on both.

  tools/factory.py plan                      what a tick would do now, and why; runs nothing
  tools/factory.py tick [--dry-run]          one round: at most one item per role (launchd runs this)
  tools/factory.py run triage N              triage fm1-dock's issue N now (also: builder N, the issue's spec)
  tools/factory.py run fixer N               the fixer on the factory's pull request N
  tools/factory.py run reviewer N [--dock]   the reviewer on the factory's pull request N (--dock: fm1-dock's)
  tools/factory.py run builder 0 --spec F --dry-run    the builder on a local spec, never pushed (a trial)
  tools/factory.py labels                    create the factory's labels on both repositories
  tools/factory.py ledger                    the runs so far, and what they cost
  tools/factory.py open                      open the factory: a tick every TICK_S (launchd), status issue says so
  tools/factory.py close                     close it: no more ticks (a run under way finishes)
  tools/factory.py status                    open or closed, the last tick, the agent working now
  --base BRANCH   what the builder's worktree starts from (default main)
  --dry-run       run the agent, then print what would be posted or pushed instead of doing it
  --roles R,...   the roles a tick runs (default triage,reviewer,fixer,builder)

Whether the factory is open, and what it is doing, is the pinned issue "Factory status" on the factory's
repository (label factory-status): every tick and every agent run updates it, and a macOS notification marks an
agent's start and end. A Mac asleep stops ticking without closing: the issue says when the factory was last seen.

State is on GitHub (labels, marked comments): any Mac with this script and `gh` signed in can pick work up. Local
state is ~/.fm1-factory: a clone of each repository (repos/), one worktree per job (wt/), the ledger (ledger.jsonl),
the agents' logs (logs/), a lock. The agents read fm1-dock's tree (the module contract, its modules) from a fresh
worktree of its main, which is also their FM1_DOCK.

Limits: one builder at a time and at most MAX_OPEN agent pull requests; FIX_TRIES fixer runs per pull request,
then needs-human; each run capped at its role's BUDGET_USD. The builder starts only when the maintainer (the
signed-in gh user, or FACTORY_MAINTAINER) added agent-ready: the label's event is checked, not just its presence."""
import argparse
import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".fm1-factory"))
FACTORY_REPO = os.environ.get("FACTORY_REPO", "joakimeriksson/fm1-dock-mf")
DOCK_REPO = os.environ.get("FACTORY_DOCK_REPO", "joakimeriksson/fm1-dock")
CHECK_WORKFLOW = {FACTORY_REPO: "check.yml", DOCK_REPO: "module-check.yml"}
MAX_OPEN = 2
FIX_TRIES = 2
BUDGET_USD = {"triage": 2.0, "reviewer": 3.0, "builder": 25.0, "fixer": 8.0}
MODEL = os.environ.get("FACTORY_MODEL", "")             # empty: Claude Code's default
TICK_S = 600                                            # launchd's interval
JOB = "se.fm1.factory"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{JOB}.plist"
STATUS_MARK = "<!-- factory:status -->"
SPEC_MARK = "<!-- factory:spec -->"
REVIEW_MARK = "<!-- factory:review sha={} -->"
LABELS = {                                              # (repositories: d fm1-dock's issues, f the factory's PRs)
    "module-request": ("1d76db", "a request for a new module: the triage agent drafts its spec", "d"),
    "triaged": ("c5def5", "the triage agent posted a draft spec", "d"),
    "agent-ready": ("0e8a16", "the maintainer approved the spec: the builder agent may start", "d"),
    "agent-building": ("fbca04", "the builder agent has a pull request open for it in fm1-dock-mf", "d"),
    "fix-1": ("f9d0c4", "the fixer agent ran once", "f"),
    "fix-2": ("f9d0c4", "the fixer agent ran twice", "f"),
    "needs-human": ("b60205", "the agents stopped: the maintainer decides", "df"),
    "factory-status": ("5319e7", "the factory's status issue: open or closed, and what it is doing", "f"),
}

READ = ["Read", "Grep", "Glob"]
BUILD = READ + ["Edit", "Write", "Bash(tools/check_module.py:*)", "Bash(python3 tools/check_module.py:*)",
                "Bash(tools/hbsim.py:*)", "Bash(python3 tools/hbsim.py:*)",
                "Bash(git add:*)", "Bash(git commit:*)", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
                "Bash(ls:*)", "Bash(tail:*)", "Bash(head:*)", "Bash(wc:*)"]
TOOLS = {"triage": READ, "reviewer": READ, "builder": BUILD, "fixer": BUILD}


# ---- GitHub and git

def sh(*cmd, cwd=None, check=True, env=None):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, env=env)
    if check and r.returncode:
        raise SystemExit(f"factory: {' '.join(map(str, cmd))[:200]}: {(r.stderr or r.stdout).strip()[-500:]}")
    return r.stdout


def gh(*args, check=True):
    return sh("gh", *args, check=check)


def ghj(*args):
    out = gh(*args)
    return json.loads(out) if out.strip() else None


def maintainer():
    return os.environ.get("FACTORY_MAINTAINER") or gh("api", "user", "-q", ".login").strip()


def clone(repo):
    """this Mac's clone of repo (owner/name), fetched"""
    d = HOME / "repos" / repo.split("/")[1]
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        sh("gh", "repo", "clone", repo, d, "--", "-q")
    sh("git", "fetch", "-q", "--prune", "origin", cwd=d)
    return d


def worktree(repo, name, start, branch=None, new_branch=False):
    """a fresh worktree wt/NAME of repo at origin/START (new_branch: on a new local branch BRANCH)"""
    base = clone(repo)
    wt = HOME / "wt" / name
    if wt.exists():
        sh("git", "worktree", "remove", "--force", wt, cwd=base, check=False)
        shutil.rmtree(wt, ignore_errors=True)
    sh("git", "worktree", "prune", cwd=base)
    wt.parent.mkdir(parents=True, exist_ok=True)
    if new_branch:
        sh("git", "worktree", "add", "-q", "-B", branch, wt, f"origin/{start}", cwd=base)
    else:
        sh("git", "worktree", "add", "-q", "--detach", wt, f"origin/{start}", cwd=base)
        if branch:
            sh("git", "checkout", "-q", "-B", branch, cwd=wt)
    return wt


def dock_tree():
    """fm1-dock's main, fresh: what the agents read the module contract from, and their FM1_DOCK"""
    return worktree(DOCK_REPO, "fm1-dock", "main")


def issue(n):
    return ghj("issue", "view", str(n), "-R", DOCK_REPO, "--json", "number,title,body,labels,comments,state,author")


def pr(repo, n):
    return ghj("pr", "view", str(n), "-R", repo, "--json",
               "number,title,body,labels,headRefName,headRefOid,files,comments,isDraft,state,author")


def labels_of(item):
    return {l["name"] for l in item.get("labels", [])}


def label(repo, kind, n, add=(), remove=(), dry=False):
    args = [kind, "edit", str(n), "-R", repo, *[x for a in add for x in ("--add-label", a)],
            *[x for r in remove for x in ("--remove-label", r)]]
    if dry:
        print(f"  (dry run) gh {' '.join(args)}")
    else:
        gh(*args)


def comment(repo, kind, n, body, dry=False):
    if dry:
        print(f"  (dry run) comment on {repo} {kind} #{n}:\n" + "\n".join("    | " + ln for ln in body.splitlines()))
    else:
        gh(kind, "comment", str(n), "-R", repo, "--body", body)


def labelled_by(n, name):
    """who added label `name` to fm1-dock's issue n last"""
    ev = ghj("api", f"repos/{DOCK_REPO}/issues/{n}/events", "--paginate") or []
    who = [e["actor"]["login"] for e in ev if e.get("event") == "labeled" and e.get("label", {}).get("name") == name]
    return who[-1] if who else None


def check_run(repo, branch, sha=None):
    """the module check's run of branch (at sha) in repo: (status, conclusion, run id), or None"""
    runs = ghj("run", "list", "-R", repo, "--branch", branch, "--workflow", CHECK_WORKFLOW[repo], "-L", "5",
               "--json", "databaseId,headSha,status,conclusion") or []
    runs = [r for r in runs if not sha or r["headSha"] == sha]
    return (runs[0]["status"], runs[0]["conclusion"], runs[0]["databaseId"]) if runs else None


def spec_of(item, who):
    """the latest spec comment (SPEC_MARK) by the maintainer, its text"""
    specs = [c["body"] for c in item.get("comments", []) if SPEC_MARK in c["body"] and c["author"]["login"] == who]
    return specs[-1] if specs else None


def spec_dir(spec):
    m = re.search(r'^\s*dir\s*=\s*"([a-z0-9_]+)"', spec or "", re.M)
    return m[1] if m else None


# ---- the agents

def ledger(entry):
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "ledger.jsonl", "a") as f:
        f.write(json.dumps({"at": datetime.datetime.now().isoformat(timespec="seconds"), **entry}) + "\n")


def agent(role, data, cwd, item, dock):
    """run role's agent in cwd (a worktree of the factory) with data appended to its prompt, fm1-dock's tree at dock;
    its final text, and the ledger entry"""
    prompt = (FACTORY / "agents" / f"{role}.md").read_text() + "\n\n# Your input\n\n" + \
        f"fm1-dock (the host: its module contract, docs and modules, to read) is at {dock}; it is also $FM1_DOCK.\n\n" + data
    cmd = ["claude", "-p", "--output-format", "json", "--permission-mode", "dontAsk", "--no-session-persistence",
           "--max-budget-usd", str(BUDGET_USD[role]), "--add-dir", str(dock), "--allowedTools", *TOOLS[role]]
    if MODEL:
        cmd += ["--model", MODEL]
    env = dict(os.environ, FM1_FACTORY_ROLE=role, FM1_DOCK=str(dock))
    print(f"  {role}: claude in {cwd} (budget ${BUDGET_USD[role]:.0f})")
    doing = f"{role} on {item}"
    notify(f"{role} started", item)
    set_status(working=doing)
    try:
        r = subprocess.run(cmd, input=prompt, cwd=cwd, capture_output=True, text=True, env=env)
    finally:
        set_status(working=None)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        out = {"result": "", "is_error": True, "subtype": f"exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}"}
    entry = {"role": role, "item": item, "cost_usd": out.get("total_cost_usd"), "turns": out.get("num_turns"),
             "error": out.get("is_error", False), "subtype": out.get("subtype"), "secs": (out.get("duration_ms") or 0) / 1e3}
    log = HOME / "logs"
    log.mkdir(parents=True, exist_ok=True)
    (log / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{role}-{item}.json").write_text(r.stdout or r.stderr)
    notify(f"{role} finished" + (" (error)" if entry["error"] else ""), f"{item}: ${entry['cost_usd'] or 0:.2f}, "
           f"{entry['turns'] or 0} turns")
    return (out.get("result") or "").strip(), entry


def fence(tag, text):
    return f"<{tag}>\n{text}\n</{tag}>\n"


def verify(wt, d, dock):
    """the dispatcher's own run of the check: never the agent's word for it"""
    r = subprocess.run([sys.executable, "tools/check_module.py", d], cwd=wt, capture_output=True, text=True,
                       env=dict(os.environ, FM1_DOCK=str(dock)))
    return r.returncode == 0, (r.stdout + r.stderr).strip()


# ---- open, closed, working: the status issue, the launchd job, notifications

def now():
    return datetime.datetime.now().astimezone()


def notify(title, text):
    """a macOS notification (nothing elsewhere, nothing if it fails)"""
    if sys.platform == "darwin" and not os.environ.get("FACTORY_QUIET"):
        q = lambda x: x.replace("\\", "").replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{q(text)}" with title "fm1 factory" '
                        f'subtitle "{q(title)}"'], capture_output=True)


def is_open():
    """the launchd job is loaded: ticks run"""
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{JOB}"], capture_output=True).returncode == 0


def local_state(**change):
    """~/.fm1-factory/status.json: what the status issue last said (so a run can update one field)"""
    f = HOME / "status.json"
    st = json.loads(f.read_text()) if f.exists() else {}
    if change:
        st.update(change)
        HOME.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(st, indent=2) + "\n")
    return st


def today_runs():
    f = HOME / "ledger.jsonl"
    day = now().date().isoformat()
    rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    rows = [r for r in rows if r["at"].startswith(day)]
    return len(rows), sum(r.get("cost_usd") or 0 for r in rows)


def status_body(st):
    opened = st.get("open")
    head = "## \U0001F7E2 Open" if opened else "## \U0001F534 Closed"
    n, usd = today_runs()
    ts = lambda k: st.get(k) or "–"
    rows = [("Working on", st.get("working") or "nothing (idle)" if opened or st.get("working") else "–"),
            ("Last tick", ts("last_tick")), ("Open since" if opened else "Closed since", ts("since")),
            ("Agent pull requests open", f"{st.get('open_prs', '–')} of {MAX_OPEN}"),
            ("Runs today", f"{n}, ${usd:.2f}")]
    return (f"{STATUS_MARK}\n{head}\n\n| | |\n| --- | --- |\n" + "\n".join(f"| {a} | {b} |" for a, b in rows) +
            f"\n\n" + (f"Open: a maintainer's Mac runs a tick every {TICK_S // 60} minutes: triage drafts specs for "
                        f"`module-request` issues on {DOCK_REPO}, the builder starts on `agent-ready` ones, the fixer "
                        f"and the reviewer follow the pull requests. **If the last tick is more than "
                        f"{3 * TICK_S // 60} minutes old, the Mac is asleep or offline: the factory is closed in "
                        f"fact**, and requests wait.\n" if opened else
                        "Closed: no agent picks anything up. Requests (fm1-dock issues labelled `module-request`) "
                        "wait until it opens.\n") +
            "\n*Kept by `tools/factory.py` (open, close, every tick, every agent run); do not edit: it is rewritten.*")


def status_issue(create=False):
    """the status issue's number: remembered in status.json (GitHub's issue list lags behind a new issue, and a second
    one must never be made), else found by its label, else (create) made and pinned"""
    n = local_state().get("issue")
    if n and (ghj("issue", "view", str(n), "-R", FACTORY_REPO, "--json", "state") or {}).get("state") == "OPEN":
        return n
    items = ghj("issue", "list", "-R", FACTORY_REPO, "--state", "open", "--label", "factory-status", "-L", "5",
                "--json", "number") or []
    if items:
        n = items[0]["number"]
    elif not create:
        return None
    else:
        url = gh("issue", "create", "-R", FACTORY_REPO, "--title", "Factory status", "--label", "factory-status",
                 "--body", f"{STATUS_MARK}\n(being set up)").strip()
        n = int(url.rsplit("/", 1)[1])
        gh("issue", "pin", str(n), "-R", FACTORY_REPO, check=False)
    local_state(issue=n)
    return n


def set_status(**change):
    """update the status issue with change (open, working, last_tick, open_prs, since); never fails a run"""
    if os.environ.get("FACTORY_DRY_STATUS"):
        return
    st = local_state(**change)
    try:
        n = status_issue(create=True)
        gh("issue", "edit", str(n), "-R", FACTORY_REPO, "--body", status_body(st))
    except SystemExit as e:
        print(f"  (status issue not updated: {e})")


def plist():
    """the launchd job: a tick every TICK_S, with this shell's PATH for gh, claude, docker and python3"""
    tools = [shutil.which(t) for t in ("gh", "claude", "docker", "python3")]
    missing = [t for t, w in zip(("gh", "claude", "docker", "python3"), tools) if not w]
    if missing:
        raise SystemExit(f"factory: not on PATH: {', '.join(missing)}")
    path = ":".join(dict.fromkeys([*(str(Path(w).parent) for w in tools), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    env = {"PATH": path, **{k: os.environ[k] for k in ("JIELI_TOOLCHAIN", "FM1_LIVE", "FACTORY_MODEL")
                            if os.environ.get(k)}}
    x = lambda v: v.replace("&", "&amp;").replace("<", "&lt;")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- written by tools/factory.py open; removed by tools/factory.py close -->
<plist version="1.0">
<dict>
  <key>Label</key><string>{JOB}</string>
  <key>ProgramArguments</key>
  <array><string>{x(tools[3])}</string><string>{x(str(FACTORY / "tools" / "factory.py"))}</string><string>tick</string></array>
  <key>EnvironmentVariables</key>
  <dict>
{chr(10).join(f"    <key>{k}</key><string>{x(v)}</string>" for k, v in env.items())}
  </dict>
  <key>StartInterval</key><integer>{TICK_S}</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{x(str(HOME / "logs" / "tick.log"))}</string>
  <key>StandardErrorPath</key><string>{x(str(HOME / "logs" / "tick.log"))}</string>
</dict>
</plist>
"""


def do_open():
    (HOME / "logs").mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    if is_open():
        sh("launchctl", "bootout", f"gui/{os.getuid()}/{JOB}", check=False)
    PLIST.write_text(plist())
    sh("launchctl", "bootstrap", f"gui/{os.getuid()}", PLIST)
    set_status(open=True, since=f"{now():%Y-%m-%d %H:%M %Z}")
    notify("open", f"a tick every {TICK_S // 60} minutes")
    print(f"factory open: {PLIST} loaded, a tick every {TICK_S // 60} minutes (the first now); "
          f"log {HOME / 'logs' / 'tick.log'}")


def do_close():
    if is_open():
        sh("launchctl", "bootout", f"gui/{os.getuid()}/{JOB}", check=False)
    PLIST.unlink(missing_ok=True)
    busy = local_state().get("working")
    set_status(open=False, since=f"{now():%Y-%m-%d %H:%M %Z}")
    notify("closed", "no more ticks" + (f"; {busy} finishes" if busy else ""))
    print("factory closed: no more ticks" + (f" ({busy} is still running and finishes)" if busy else ""))


def do_status():
    st = local_state()
    print(f"factory {'OPEN' if is_open() else 'CLOSED'} (launchd job {JOB} {'loaded' if is_open() else 'not loaded'})")
    for k in ("working", "last_tick", "since", "open_prs"):
        print(f"  {k}: {st.get(k) or '–'}")
    n, usd = today_runs()
    print(f"  runs today: {n}, ${usd:.2f}")
    if "open" in st and st["open"] != is_open():
        print("  (the status issue says otherwise: run open or close again to set it)")


# ---- the roles: each finds its work (find) and does one item (do)

def find_triage(state):
    items = ghj("issue", "list", "-R", DOCK_REPO, "--state", "open", "--label", "module-request", "-L", "50",
                "--json", "number,labels") or []
    return [i["number"] for i in items if not {"triaged", "agent-ready", "needs-human"} & labels_of(i)]


def do_triage(n, a):
    it = issue(n)
    data = fence("issue", f"{DOCK_REPO}#{it['number']}: {it['title']}\n\n{it['body']}\n\n" + "\n\n".join(
        f"--- comment by {c['author']['login']}:\n{c['body']}" for c in it["comments"]))
    dock = dock_tree()
    wt = worktree(FACTORY_REPO, f"triage-{n}", "main")
    text, entry = agent("triage", data, wt, f"issue-{n}", dock)
    if entry["error"] or "## Draft spec" not in text:
        entry["outcome"] = "no spec"
        print(f"  triage #{n}: no spec came back ({entry['subtype']})")
    else:
        comment(DOCK_REPO, "issue", n, f"{SPEC_MARK}\n{text}\n\n---\n*Drafted by the triage agent of the module "
                f"factory ({FACTORY_REPO}). Add `agent-ready` to approve it as it stands, or edit this comment first: "
                "the builder works from the latest of these comments by the maintainer, in fm1-dock-mf.*", a.dry_run)
        label(DOCK_REPO, "issue", n, add=["triaged"], dry=a.dry_run)
        entry["outcome"] = "spec posted"
    ledger(entry)


def find_builder(state):
    if state["open_agent_prs"] >= MAX_OPEN:
        return []
    items = ghj("issue", "list", "-R", DOCK_REPO, "--state", "open", "--label", "agent-ready", "-L", "20",
                "--json", "number,labels") or []
    return [i["number"] for i in items if not {"agent-building", "needs-human"} & labels_of(i)][:1]


def do_builder(n, a):
    who = maintainer()
    if a.spec:                                  # a local trial: the spec from a file, no issue, never pushed
        if not a.dry_run:
            raise SystemExit("factory: --spec only with --dry-run (a spec the maintainer approved lives on an issue)")
        spec = Path(a.spec).read_text()
    else:
        by = labelled_by(n, "agent-ready")
        if by != who:
            print(f"  builder #{n}: agent-ready was added by {by}, not the maintainer ({who}): not starting")
            return
        spec = spec_of(issue(n), who)
    d = spec_dir(spec)
    if not spec or not d:
        print(f"  builder #{n}: no spec comment by {who} with a dir = \"...\": not starting")
        return
    branch = f"agent/{d}"
    dock = dock_tree()
    wt = worktree(FACTORY_REPO, f"build-{d}", a.base, branch, new_branch=True)
    if (wt / "modules" / d).exists():
        print(f"  builder #{n}: modules/{d} exists on {a.base} already: not starting")
        if not a.spec:
            label(DOCK_REPO, "issue", n, add=["needs-human"], dry=a.dry_run)
        return
    text, entry = agent("builder", fence("spec", spec) + f"\nRequest: {DOCK_REPO}#{n}\nBranch: {branch}\n", wt,
                        f"issue-{n}", dock)
    commits = sh("git", "log", "--oneline", f"origin/{a.base}..HEAD", cwd=wt).strip()
    ok, report = verify(wt, d, dock) if commits else (False, "no commits")
    entry.update(outcome="pass" if ok else "fail", commits=len(commits.splitlines()) if commits else 0)
    ledger(entry)
    print(f"  builder #{n}: {entry['commits']} commits; check_module {'passes' if ok else 'fails'}")
    if not commits:
        comment(DOCK_REPO, "issue", n, f"The builder agent stopped without a commit.\n\n{text[:3000]}", a.dry_run)
        label(DOCK_REPO, "issue", n, add=["needs-human"], dry=a.dry_run)
        return
    body = (text or f"For {DOCK_REPO}#{n}.") + f"\n\n---\n*Built by the builder agent (tools/factory.py) for " \
        f"{DOCK_REPO}#{n}; this Mac's tools/check_module.py {'passes' if ok else '**fails**'}. CI decides.*"
    if a.dry_run:
        print(f"  (dry run) git push origin {branch}; gh pr create -R {FACTORY_REPO} --draft --head {branch}\n" +
              "\n".join("    | " + ln for ln in body.splitlines()))
        return
    sh("git", "push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)
    gh("pr", "create", "-R", FACTORY_REPO, "--draft", "--base", a.base, "--head", branch,
       "--title", f"{d.upper()}: new module (agent)", "--body", body)
    label(DOCK_REPO, "issue", n, add=["agent-building"], dry=a.dry_run)
    comment(DOCK_REPO, "issue", n, f"The builder agent has a draft pull request for this in {FACTORY_REPO} "
            f"(branch `{branch}`).", a.dry_run)


def agent_prs():
    return [p for p in ghj("pr", "list", "-R", FACTORY_REPO, "--state", "open", "-L", "50",
                           "--json", "number,headRefName,headRefOid,labels") or []
            if p["headRefName"].startswith("agent/")]


def find_fixer(state):
    out = []
    for p in state["agent_prs"]:
        run = check_run(FACTORY_REPO, p["headRefName"], p["headRefOid"])
        if "needs-human" in labels_of(p) or not run or run[0] != "completed" or run[1] != "failure":
            continue
        out.append(p["number"])
    return out[:1]


def do_fixer(n, a):
    p = pr(FACTORY_REPO, n)
    lb = labels_of(p)
    tries = sum(f"fix-{i}" in lb for i in range(1, FIX_TRIES + 1))
    if tries >= FIX_TRIES:
        comment(FACTORY_REPO, "pr", n, f"CI is still red after {FIX_TRIES} fixer runs: over to the maintainer.", a.dry_run)
        label(FACTORY_REPO, "pr", n, add=["needs-human"], dry=a.dry_run)
        return
    branch = p["headRefName"]
    d = branch.split("/", 1)[1]
    run = check_run(FACTORY_REPO, branch, p["headRefOid"])
    failed = gh("run", "view", str(run[2]), "-R", FACTORY_REPO, "--log-failed", check=False)
    report = "\n".join(ln.split("\t", 2)[-1] for ln in failed.splitlines() if "FAIL" in ln or "ready" in ln)[-6000:]
    dock = dock_tree()
    wt = worktree(FACTORY_REPO, f"fix-{d}", branch, branch)
    spec = (wt / "modules" / d / "spec.toml").read_text() if (wt / "modules" / d / "spec.toml").exists() else ""
    who = maintainer()
    comments = "\n\n".join(f"--- {c['author']['login']}{' (maintainer)' if c['author']['login'] == who else ''}:\n"
                           f"{c['body']}" for c in p["comments"])
    before = sh("git", "rev-parse", "HEAD", cwd=wt).strip()
    text, entry = agent("fixer", fence("report", report or "(no FAIL lines in the CI log: run the check)")
                        + fence("spec", spec) + fence("comments", comments), wt, f"pr-{n}", dock)
    changed = sh("git", "rev-parse", "HEAD", cwd=wt).strip() != before
    ok, _ = verify(wt, d, dock) if changed else (False, "")
    entry.update(outcome="pass" if ok else "fail" if changed else "no change", attempt=tries + 1)
    ledger(entry)
    comment(FACTORY_REPO, "pr", n, (text or "The fixer agent gave no account.") + f"\n\n---\n*Fixer run {tries + 1} "
            f"of {FIX_TRIES} (tools/factory.py); this Mac's check "
            f"{'passes' if ok else 'fails' if changed else 'was not rerun: no commit'}.*", a.dry_run)
    if changed and not a.dry_run:
        sh("git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)
    label(FACTORY_REPO, "pr", n, add=[f"fix-{tries + 1}"] + ([] if changed else ["needs-human"]), dry=a.dry_run)


def find_reviewer(state):
    out = []
    for repo in (FACTORY_REPO, DOCK_REPO):
        prs = ghj("pr", "list", "-R", repo, "--state", "open", "-L", "30",
                  "--json", "number,headRefName,headRefOid,files,comments") or []
        for p in prs:
            if not any(f["path"].startswith("modules/") for f in p.get("files", [])):
                continue
            if any(REVIEW_MARK.format(p["headRefOid"]) in c["body"] for c in p.get("comments", [])):
                continue
            run = check_run(repo, p["headRefName"], p["headRefOid"])
            if run and run[0] == "completed" and run[1] == "success":
                out.append((repo, p["number"]))
    return out[:1]


def do_reviewer(item, a):
    repo, n = item
    p = pr(repo, n)
    diff = gh("pr", "diff", str(n), "-R", repo)
    dirs = sorted({f["path"].split("/")[1] for f in p["files"] if f["path"].startswith("modules/")})
    dock = dock_tree()
    wt = worktree(repo, f"review-{repo.split('/')[1]}-{n}", p["headRefName"])
    specs = "".join(fence("spec", (wt / "modules" / d / "spec.toml").read_text())
                    for d in dirs if (wt / "modules" / d / "spec.toml").exists())
    if len(diff) > 150_000:
        diff = diff[:150_000] + "\n[... the diff goes on: read the files in the tree]"
    text, entry = agent("reviewer", f"Pull request: {repo}#{n}; its tree is the working directory.\n\n"
                        + fence("description", f"#{n}: {p['title']}\n\n{p['body']}") + fence("diff", diff) + specs,
                        wt, f"{repo.split('/')[1]}-pr-{n}", dock)
    entry["outcome"] = "review posted" if text.startswith("## Review") else "no review"
    ledger(entry)
    if entry["outcome"] == "review posted":
        comment(repo, "pr", n, f"{REVIEW_MARK.format(p['headRefOid'])}\n{text}\n\n---\n*The reviewer agent of the "
                f"module factory ({FACTORY_REPO}), at {p['headRefOid'][:7]}: a second read, not a decision.*", a.dry_run)
    else:
        print(f"  reviewer {repo}#{n}: no review came back ({entry['subtype']})")


ROLES = {"triage": (find_triage, do_triage), "reviewer": (find_reviewer, do_reviewer),
         "fixer": (find_fixer, do_fixer), "builder": (find_builder, do_builder)}


def state():
    prs = agent_prs()
    return {"agent_prs": prs, "open_agent_prs": len(prs)}


def name_of(item):
    return f"{item[0]}#{item[1]}" if isinstance(item, tuple) else f"#{item}"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("plan", "tick", "run", "labels", "ledger", "open", "close", "status"))
    ap.add_argument("role", nargs="?", choices=tuple(ROLES))
    ap.add_argument("n", nargs="?", type=int)
    ap.add_argument("--base", default="main")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dock", action="store_true", help="run reviewer N: N is fm1-dock's pull request")
    ap.add_argument("--spec", help="builder: a spec from this file instead of an issue (with --dry-run; N is 0)")
    ap.add_argument("--roles", default="triage,reviewer,fixer,builder", help="the roles a tick runs, in order")
    a = ap.parse_args()
    if a.cmd == "labels":
        for name, (color, desc, where) in LABELS.items():
            for repo in [r for k, r in (("d", DOCK_REPO), ("f", FACTORY_REPO)) if k in where]:
                gh("label", "create", name, "-R", repo, "--color", color, "--description", desc, "--force")
                print(f"label {name} on {repo}")
        return
    if a.cmd in ("open", "close", "status"):
        {"open": do_open, "close": do_close, "status": do_status}[a.cmd]()
        return
    if a.cmd == "ledger":
        f = HOME / "ledger.jsonl"
        rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        for r in rows:
            print(f"{r['at']}  {r['role']:<8} {r['item']:<16} ${r.get('cost_usd') or 0:6.2f}  {r.get('turns') or 0:>3} "
                  f"turns  {r.get('outcome', '')}")
        print(f"{len(rows)} runs, ${sum(r.get('cost_usd') or 0 for r in rows):.2f}")
        return
    HOME.mkdir(parents=True, exist_ok=True)
    lock = open(HOME / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("factory: another tick is running")
        return
    if a.dry_run:
        os.environ["FACTORY_DRY_STATUS"] = "1"              # a dry run leaves the status issue alone
    if a.cmd == "run":
        if not a.role or a.n is None:
            raise SystemExit("factory: run ROLE N")
        n = ((DOCK_REPO if a.dock else FACTORY_REPO), a.n) if a.role == "reviewer" else a.n
        ROLES[a.role][1](n, a)
        return
    st = state()
    print(f"{FACTORY_REPO} (modules) and {DOCK_REPO} (requests): {st['open_agent_prs']} agent pull requests open "
          f"(at most {MAX_OPEN}); maintainer {maintainer()}")
    for role in a.roles.split(","):
        find, do = ROLES[role]
        todo = find(st)
        print(f"{role}: {', '.join(name_of(x) for x in todo) if todo else 'nothing to do'}")
        if a.cmd == "tick" and todo:
            do(todo[0], a)
    if a.cmd == "tick":
        set_status(open=is_open(), last_tick=f"{now():%Y-%m-%d %H:%M %Z}", open_prs=len(agent_prs()), working=None)


if __name__ == "__main__":
    main()
