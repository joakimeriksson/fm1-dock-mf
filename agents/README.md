# The module factory's agents: the operating manual

Four roles, each a headless Claude Code run (`claude -p`) started by `tools/factory.py` (the dispatcher) on a
maintainer's Mac. A role's prompt is its file here; `CLAUDE.md` at the root holds the rules every role works under.
Requests are issues on fm1-dock; modules are built here, in fm1-dock-mf, on `agent/<module>` branches with draft
pull requests here. Two decisions stay with the maintainer: approving a spec (`agent-ready`), and accepting a module
after listening to it, and playing it on an FM-1, before the merge.

| Role | Starts when | Gets | Gives back |
| --- | --- | --- | --- |
| [triage](triage.md) | an fm1-dock issue labelled `module-request` has no spec | the issue (as data) | a draft spec, which the dispatcher posts |
| [builder](builder.md) | the maintainer adds `agent-ready` after the spec's last edit | the approved spec | files in `modules/<dir>/`, and the PR's account |
| [fixer](fixer.md) | the check is red on an `agent/*` PR's head (twice per PR at most) | the failing lines, the spec | files in `modules/<dir>/`, and a comment |
| [reviewer](reviewer.md) | the check is green on a module PR's head (here or on fm1-dock), not yet reviewed there | that commit's tree, diff and spec | a review, which the dispatcher posts |

## What an agent can and cannot do

Enforced by the dispatcher, not only asked for in the prompts:

- **A sandbox, not a repository.** An agent works in a plain directory exported from git (`git archive`): no `.git`,
  no git command allowed, so no hooks or git configuration it could plant. fm1-dock's tree, which it reads, is a
  fresh worktree made read-only (all but its `build/`).
- **Trusted tools only.** The builder and fixer may run exactly two programs: this checkout's
  `tools/check_module.py` and `tools/hbsim.py`, by their full paths (never copies in the sandbox), plus `ls`,
  `head`, `tail`, `wc`. Claude Code runs with project settings only (none of your user-level allow rules, hooks or
  plugins), no MCP servers, and an environment holding no GitHub token (`AGENT_ENV` lists what passes).
- **Only `modules/<dir>/` comes back.** After the run every file in the sandbox is compared with the export. Any
  change outside `modules/<dir>/` (but `build/` output), a symbolic link, a special file, a hidden or oddly named
  file, a file that is not UTF-8 text or is over 512 KiB, anything shaped like a credential, or any change to the
  approved `spec.toml` rejects the whole run: `needs-human`, a comment listing the paths, nothing published. Then
  only the module's regular files are copied into a worktree the agent never saw, and the dispatcher commits them.
- **The check that decides is the dispatcher's**, from this checkout, on that commit, with a fresh fm1-dock tree;
  then CI's on GitHub. A module's own code runs only inside the harness's Docker container (no network; the trees
  read-only; only the output directory writable) or inside fm1-emu.

## Jobs that survive a crash

- **Approval is bound to a spec.** The builder takes the TOML of the latest spec comment by the maintainer, and only
  if `agent-ready` was added by the maintainer *after* that comment's last edit. Edit an approved spec, and it must be
  approved again (remove and add `agent-ready`). The spec's SHA-256 is in `modules/<dir>/spec.toml`, in every
  commit's `Factory-Spec:` trailer and in the PR.
- **Reconciled before work.** For a request: an open or merged PR on `agent/<dir>` means done (the label and the
  issue comment are repaired if a crash lost them); a closed PR, or a branch not built from this spec for this
  request, means `needs-human`; a branch built from this spec without a PR gets its PR, without a rebuild.
- **Local state** (`~/.fm1-factory/jobs/`) keeps a built and verified commit, so a failure while pushing resumes at
  the push. `tools/factory.py jobs` lists them.
- **No force-push.** A new branch is pushed plainly (refused if it exists); the fixer's commit is a fast-forward of
  the commit it fixed (refused if anyone pushed meanwhile). Nothing is ever overwritten.
- **Bound to commits.** The fixer, the reviewer and `accept` act on a pull request's exact head, and only after the
  check ran on that commit; a review names its commit, and a new commit is reviewed again.
- **Attempts are counted before a run:** the builder's in its job file (at most 2 for a spec), the fixer's by adding
  `fix-1` / `fix-2` before the agent starts. A crash still counts.

## Running it

On the Mac that runs the agents: signed in to `gh` (with `gh auth setup-git`, so git can push over HTTPS) and to
Claude Code, Docker running, the JieLi toolchain and fm1-live in place, as for `tools/check_module.py`.

```sh
tools/factory.py labels                       # once: the labels where they belong
tools/factory.py plan                         # what a tick would do now; runs nothing
tools/factory.py run triage 160 --dry-run     # one role on one item; prints what it would post (the agent runs: it costs)
tools/factory.py run builder 0 --spec tests/specs/pebble.md --dry-run    # a builder trial, never published
tools/factory.py open                         # the launchd job: a tick now, then every 10 minutes
tools/factory.py status                       # what it is doing
tools/factory.py close                        # no new work; a run under way finishes, then the job is unloaded
tools/factory.py close --now                  # unload at once: a run under way is stopped (it resumes at the next open)
tools/factory.py ledger | jobs                # the runs and what they cost; the jobs' local state
```

**Status.** `status` and the pinned issue **Factory status** (fm1-dock-mf) say one of: *closed*; *closing* (a run
finishing); *open, idle*; *open, busy* (which run, since when); *stale* (past *Fresh until*: no tick, or no
heartbeat from a running agent, for 30 minutes: the Mac is asleep or offline). A last problem (a failed run, a role
that raised, the day's ceiling) is shown beside it. `status.json` is written atomically under a lock; posting the
issue may fail without stopping any work (the error is kept in `status.json`).

**Limits.** Each run: a time limit (`TIMEOUT_S`: triage 15 min, reviewer 20, fixer 45, builder 90; the agent is
killed with its whole process group) and a cost cap (`BUDGET_USD`). Each day: `FACTORY_DAILY_USD` (default $40). A
run starts only if its cap still fits under what was spent or reserved today (a run that started without reporting
its cost counts at its cap). A run that hits its cap, its time limit or the ceiling is shown as such in the status
and the ledger; a builder that fails twice for one spec stops with `needs-human`.

## The maintainer's verdicts

The check passing is not acceptance. After listening to a PR's renders (CI's artifact, or `build/check/<dir>/`):

```sh
tools/factory.py accept 12 --listened --note "in tune, no clicks"
tools/factory.py accept 12 --hardware --note "played on an FM-1, 30 min, no TOO SLOW"
```

Each sets a commit status (`factory/listened`, `factory/hardware`) on the PR's head commit, only if the check passed
there. GitHub keeps a status on that commit alone, so any later push clears both. To make them required, add them to
`main`'s branch protection with the `check` job (the maintainer's call; not done by the factory).

## Testing the factory itself

```sh
python3 -m unittest discover -s tests/factory -v    # the orchestration, deterministic (CI: factory.yml)
python3 tests/factory/demo.py                       # a MOCKED end-to-end run, with a crash and a repair
python3 tests/factory/launchd_smoke.py              # macOS: stopping the job stops a running agent (no agent runs)
python3 tests/broken/expect.py                      # the module check still catches what it must
```

## What is not enforced

- **What an agent reads.** Claude Code's file tools may read outside the sandbox (your home directory included).
  The environment carries no token and the agent has no network tool, so the way out is publication, which is why
  files shaped like a credential are refused; a secret in another shape could still be copied into a module file.
  Keep the factory's Mac account free of secrets it does not need, or run the factory under a user of its own.
- **Claude Code's own rules.** That an allowed `Bash(...)` prefix cannot be widened (`;`, `&&`, `$(...)`), and that
  file edits stay in the working directories, are Claude Code's permission checks; the dispatcher does not repeat
  them. Its inspection afterwards catches edits inside the sandbox, not elsewhere: the trusted checkout is outside the
  working directories, and fm1-dock's tree is read-only and made fresh for each check.
- **The compiler.** A module's `cflags` reach the JieLi clang (in fm1-dock's build container, which mounts its trees
  writable). A flag that loads a plugin would need a binary file, which the sandbox rules refuse to import, but it
  could still run during the agent's own check of its sandbox.
- **One Mac.** Job files are local; a second Mac would see a half-finished build only through GitHub (a branch
  without a PR is still recovered; a build that never pushed would run again there).
- **The device.** Every check is on this computer or in fm1-emu. Nothing is known about a module on an FM-1 until
  `factory/hardware` says a person played it there.
