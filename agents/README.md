# The module factory's agents: the operating manual

Five roles, each a headless Claude Code run (`claude -p`) started by `tools/factory.py` (the dispatcher) on a
maintainer's Mac. A role's prompt is its file here; `CLAUDE.md` at the root holds the rules every role works under.
Everything happens here, in fm1-dock-mf: requests are its issues, and modules are built on `agent/<module>` branches
with draft pull requests here. fm1-dock uses what is built; the factory only reads its tree, to build against. Every agent run costs money, so every one needs an operator's authorization (below). Two
decisions stay with the maintainer: approving a spec (`agent-ready`), and accepting a module after listening to it,
and playing it on an FM-1, before the merge.

| Role | Starts when (and only if authorized) | Gets | Gives back |
| --- | --- | --- | --- |
| [triage](triage.md) | an operator labelled an issue here `module-request`, and it has no spec; or, for the next round, labelled it `next-round` | the issue, and comments up to the label (later ones: operators' only); for a round, the last spec, the comments since and the module as it stands | questions (at most three a run, until answered) or a draft spec; the dispatcher posts them |
| [planner](planner.md) | as the builder, just before it: once per approved spec | the approved spec; reads the rules, the contract and the base module | a plan, which the dispatcher commits as `modules/<dir>/PLAN.md` and posts on the request |
| [builder](builder.md) | an operator added `agent-ready` after the operator's spec comment was last edited | the approved spec, the plan, a failed earlier attempt's notes, and for a next milestone the findings the last one's review left open | files in `modules/<dir>/`, and the PR's account |
| [fixer](fixer.md) | the check is red on a factory job's PR, at a commit the factory pushed (twice per PR at most); or its review has must-fix or should-fix findings or questions (the review round; a second only while a must fix is open) | the failing lines, or the review's findings and the answers; the spec, operators' comments | files in `modules/<dir>/`, and a comment |
| [reviewer](reviewer.md) | the check is green on a factory job's PR at the factory's commit, or an operator authorized that exact commit | that commit's tree, diff and spec; it may run the factory's own check and harness on that tree | its findings as JSON; the dispatcher writes and posts the review |

## Authorization: deny by default

Anyone may open an issue or a pull request here: that is intake, and it starts nothing. Paid work starts only when an **operator**, a GitHub login in the allowlist, authorized it, and the
dispatcher checks that through what GitHub itself records: who added a label (the issue's events), who wrote a
comment, who set a commit status. A label's name, a comment's text ("approved", "/agent-ready"), a branch called
`agent/...`, a green check or the environment never authorize anything.

**The allowlist** is `~/.config/fm1-factory/operators.toml` (or `$FACTORY_OPERATORS`), outside every worktree and
sandbox. It must be a regular file (not a link), owned by the user running the factory and writable by no one else:

```toml
operators = ["joakimeriksson"]                  # GitHub logins; nobody else authorizes paid work
repos = ["joakimeriksson/fm1-dock-mf", "joakimeriksson/fm1-dock"]
job_budget_usd = 45                             # a round's plan, builds, fixes and reviews, when its spec sets none
# limits on what an approved spec may ask for (optional; the defaults in brackets):
max_round_usd = 150                             # a spec's [budget] usd at most                  [job_budget_usd]
max_run_usd = 50                                # a spec's [budget] <role>_run at most           [25: the builder's cap]
daily_usd = 60                                  # the day's ceiling, over $FACTORY_DAILY_USD     [$FACTORY_DAILY_USD, 40]
clarify_usd = 6                                 # one clarification session's triage runs, all together   [6]
clarify_rounds = 4                              # its triage runs at most, retries included (1-10)        [4]
# fewer stops (optional; none: the factory asks and stops, as it always did):
default_after_h = 4                             # a question unanswered this long takes its recommended default [none]
listen_stops = false                            # a listen milestone is said, and the next one is built meanwhile [true]
```

**Fewer stops** are the operators' to allow, here and nowhere else. With `default_after_h`, a planner's, builder's,
fixer's or reviewer's question left unanswered that many hours takes the recommended answer it came with: the
factory says so once where it asked, and the work goes on. A question whose answer changes the approved spec, or
one without a recommended answer, still waits. With `listen_stops = false`, the factory says on the request that a
listen milestone is ready to listen to and builds the next one meanwhile; a must fix open after the review rounds,
a milestone that redefines an earlier target and a spent budget still stop it. Your verdict (`accept --listened`)
and `next-round` stay how you change course.

**A round's budget is in its spec.** An approved spec may have a `[budget]` (triage proposes one; the operator edits
it like any part of the spec, before adding `agent-ready`):

```toml
[budget]
usd = 100          # this round: its plan, its builds, its fixes and its reviews together
builder_run = 40   # one builder run at most (also planner_run, fixer_run, reviewer_run)
```

Nothing else may be in it. Approval covers it: an edit after `agent-ready` lapses the approval, as any edit does. A
spec asking for more than the allowlist's limits (or a `[budget]` that is not plain numbers) is not built: the
request gets `needs-human` and a comment saying which limit; lower the spec, or raise the limit in the allowlist,
which only this user can write. With no `[budget]`, `job_budget_usd` and the roles' default caps (`BUDGET_USD`)
apply. The PR's table shows the round's budget and what it has spent.

Missing, malformed, too open, or `gh` signed in as someone who is not an operator: nothing runs, and the status
says so. Any error while checking (GitHub down, a field missing) is a denial too.

**What a grant is bound to.** Each grant names the repository, the issue or pull request, the role, the content
(the approved spec's SHA-256, or a commit) and a budget, and the ledger records it with every run.

| Role | Authorized by | Void when |
| --- | --- | --- |
| triage | `module-request`, last added by an operator (one clarification session, `clarify_usd` and `clarify_rounds`) | the label is removed or last added by someone else; the issue edited by a non-operator since |
| triage, next round | `next-round`, last added by an operator | as triage |
| builder | `agent-ready`, last added by an operator after the operator's spec comment was last edited | the same, or the spec edited since; the round's budget is spent; the spec's `[budget]` over the allowlist's limits |
| fixer | the factory's own job: its PR's head is a commit the dispatcher pushed, and the build's approval still holds | any other commit on the branch; `agent-ready` removed; `needs-human`; the round's budget is spent. Never a fork, never a PR without a job on this Mac |
| reviewer | as the fixer, or an operator's commit status `factory/authorize-reviewer` on the PR's exact head | a new commit (a status belongs to one commit); the status revoked |

A commit someone else pushes onto a factory branch (or any outside PR) is not authorized until an operator has
looked at that commit and said so:

```sh
tools/factory.py authorize 12 --role reviewer [--budget 3]       # a factory PR, at its current head
tools/factory.py authorize 14 --role reviewer                   # an outside PR here (a fork's included)
tools/factory.py authorize 12 --role fixer                       # a factory job's PR, after an outside commit
tools/factory.py revoke 12 --role reviewer
```

The grant is a commit status set by the signed-in operator on that one commit; the budget is capped by the role's
cap and `job_budget_usd`. A grant set by anyone who is not an operator (a collaborator, a workflow's token) is a
denial, not a grant.

**Checked twice.** When the work is found, and again immediately before the agent starts: a label removed, a commit
pushed or a grant revoked in between, and the agent never starts (the ledger records a `denied` row). A tick, `run`
and a local `--spec` trial go through the same checks; `accept`, `authorize` and `revoke` need an operator as well.

**Revoking.** Remove `agent-ready` (or `module-request`) from the issue, label the PR `needs-human`, or
`tools/factory.py revoke`. To stop everything, `tools/factory.py close`, or empty the allowlist.

**GitHub Actions on outside pull requests.** CI (`check.yml`) runs a module's code on GitHub's runners, but never
authorizes an agent. Each repository has its own setting for whether an outside contributor's PR runs workflows at
all: *Settings → Actions → General → Approval for running fork pull request workflows from contributors*. Both
repositories are on GitHub's default, *Require approval for first-time contributors* (read on 2026-12-05). The
stricter choice is **Require approval for all external contributors**, so that every outside PR's CI waits for you.
Set it on both, by hand or with:

```sh
for r in joakimeriksson/fm1-dock-mf joakimeriksson/fm1-dock; do
  gh api -X PUT repos/$r/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors
done
```

The factory does not change repository settings.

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
- **Edits only in the module.** The builder and fixer have `Edit` only for `modules/<dir>/**` and `build/**` of their
  own sandbox, as absolute paths (`Edit(//...)`, which Claude Code applies to `Write` too); never a bare `Edit`, which
  reaches beyond the working directories.
- **The checkout that judges is checked.** No tick or `run` starts while this checkout has changes (`git status`, as
  the operator's work in progress would). Its commit is recorded before an agent runs, and its check judges nothing
  unless the checkout is still clean and at that commit: otherwise `needs-human`, nothing published.
- **Nothing an agent writes is posted unread.** An agent's text with anything shaped like a credential in it is held
  back whole: not posted, not committed, `needs-human` with a fixed message; the text stays in the run's log here.
  Every comment and pull request body goes through the same scan, and is cut at 60 000 characters.
- **The reviewer runs from `main`.** Its working directory is an export of this repository's `main`, so the
  `CLAUDE.md` and project settings of the run are the factory's. The pull request's tree is a second directory it
  reads, with its `.claude/` directories removed (Claude Code loads an added directory's skills, agents, commands
  and plugin settings); the diff still shows them.
- **The check that decides is the dispatcher's**, from this checkout, on that commit, with a fresh fm1-dock tree;
  then CI's on GitHub. A module's own code runs only inside the harness's Docker container (no network; the trees
  read-only; only the output directory writable) or inside fm1-emu.

## Clarification: from a vague request to a spec

A request may be one line ("I want a new bass synth module"). Triage then asks before it drafts, on the issue, and
the spec it drafts in the end already holds the answers: the builder never reads the conversation.

1. **An operator adds `module-request`.** That one label authorizes the whole session: its triage runs share the
   allowlist's `clarify_usd` and stop after `clarify_rounds` runs (retries count); the last run must return a spec,
   with defaults for what is still open. Adding the label again starts a new session.
2. **Triage asks at most three questions** (each with an id, why it matters, choices with their consequence and a
   recommended default), posted once, marked `<!-- factory:questions triage-N round=k -->`; the issue gets
   `awaiting-input`. A request that is clear enough gets its spec at once.
3. **Answers.** One line per question, beginning with its id: `sound: B`, `priority: CPU, it shares the FM-1`. A line
   `defaults` takes the recommended answer for the rest. Answers count from the operators, and from the logins an
   operator names in an unedited comment `factory: answerers @alice` (named, never pinged). An answerer gives
   design answers only: approval, budgets and the answerers stay the operators'. Other comments are not read as
   answers; an edited answer counts as edited.
4. **Nothing runs while it waits.** The dispatcher reads the comments itself each tick (no agent, no money) and
   starts triage again only when every open question has an authorized answer it has not used. The status page
   lists each waiting question and who answers it.
5. **The spec** comes as before, with what was decided, the proposed defaults and the checks left to a person.
   `awaiting-input` comes off, `triaged` on. **Answering never starts a build:** an operator still adds
   `agent-ready`, bound to the spec as it stands (an edit after it needs it again).

The job's state is in `~/.fm1-factory/jobs/triage-N.json` (`clarifying`, `awaiting-input`, `posting`,
`awaiting-approval`), with every question and answer; a crash after a run posts its result without running again.

**During production.** The planner, the builder and the fixer may also stop to ask, for an ambiguity or a
contradiction that changes what is built or how it is checked (never to widen a test or the scope). The job pauses
(phase `awaiting-input`), the questions go on the request (the fixer's on its pull request), and the builder's work so
far is kept for its next run; a question is not a failed attempt, and a job asks twice at most, then `needs-human`.
A question marked as changing the spec waits after its answer too, until an operator has put the answer into the spec
and added `agent-ready` again.

An example (MOCKED: `python3 tests/factory/demo_clarify.py` plays it with fake agents and a fake GitHub):

> **joakimeriksson** (opens #21, labels it `module-request`): I want a new bass synth module.
>
> **factory**: Before drafting the spec, the factory needs a few answers (round 1).
> **`type`**: A synth played from the keys, or a sequenced bass line? A: played, B: sequenced. *Recommended:* A
> **`sound`**: Which bass? A: a 303-like squelch (filter, accent), B: a deep sub (sine and a little drive), C: a
> Moog-like fat line (two saws, a ladder filter). *Recommended:* A
> **`priority`**: CPU or richness? A: CPU (one voice, about 15 %), B: richness (two oscillators, about 30 %).
>
> **joakimeriksson**: `factory: answerers @alice`
>
> **alice**: type: A · sound: C, but darker · priority: B
>
> **factory**: (round 2) **`glide`**: Glide between held notes? A: always, B: only legato, C: none. *Recommended:* B
>
> **alice**: defaults
>
> **factory**: *Draft spec: BASS1*, with "Decided in the conversation", "Proposed defaults" and "Remaining human
> checks".
>
> **joakimeriksson** (adds `agent-ready`): the planner and the builder start.

## Rounds: improving a module on the same request

A request does not end with its first pull request. To change or extend the module, comment on the same issue what
you want, then add `next-round` (an operator's label, like the others):

1. **Triage drafts round k's spec** from round k-1's approved spec, the comments since it (an outsider's comment
   after the label is not read), and the module as it stands: the open pull request's head, or `main` once merged.
   The spec is the whole module after the round, not only what is new, with a `[budget]` for the round. It is posted
   marked `<!-- factory:spec round=k -->`; `next-round`, `agent-ready` and `agent-building` are taken off.
2. **The operator approves it** exactly as round 1: edit it if needed, then add `agent-ready`.
3. **The planner and the builder** start from the module as round k-1 left it:
   - its pull request still **open**: the round is stacked onto the same branch, a fast-forward, and announced on
     the same PR (`## Round k`, with its table). The PR's head must be a commit the factory pushed; someone else's
     commit on it stops the round (`needs-human`) before any agent runs. The PR's `fix-N` labels are cleared: the
     fixer's two tries start again.
   - either way, a round's agents read `main`'s rules, tools and docs, with the module as the last round left it;
     a stacked round merges `main` into the branch first (a merge commit, checked before any agent runs: a
     conflict stops it).
   - **merged**: a new branch `agent/<dir>-r<k>` from `main` and a new draft PR. A released module's change must
     raise `version` in `module.cfg`, or the round stops.
   - closed without merging: `needs-human`.
4. Each round's commits carry `Factory-Round: k`, its `spec.toml` and `PLAN.md` replace the last round's, and its job
   is `build-<n>-r<k>` (round 1's stays `build-<n>`). A round's budget is its own: round 1's spending does not count
   against round 2's.

## Milestones: one approval, several rounds

A spec may list its rounds in order, as `[[milestones]]` (`name`, `what`, and `listen = true` where the maintainer
wants to stop and listen), with one `[budget]` for all of them. Each `[[accept]]` and `[[targets]]` may say which
milestone it is due from (`milestone = "<name>"`; none: the first). `tools/milestones.py` has the rules; a spec they
reject stops before any agent (`needs-human`, and why). The operator approves the whole spec once, with `agent-ready`:
the approval is bound to its SHA-256, like any spec's, and an edit lapses it for every milestone not yet built.

1. **Milestone 1** is planned and built like round 1. The dispatcher writes `# milestone: 1 of N, <name>` into
   `spec.toml`'s header (outside the approved TOML and its hash); the check (here and in CI) holds the module to the
   criteria due by that milestone, and says which later ones it did not check yet.
2. **Each next milestone** is planned and built onto the same pull request, stacked as a round is, **without a new
   approval**, once all of these hold on the PR's head: the check is green, the reviewer has reviewed it, no review
   round is under way, and the review has no must-fix open. The spec's budget must still hold a planner and a
   builder run at their caps (set `planner_run` and `builder_run` in `[budget]` to reach further). The planner and the
   builder get the list (built, this one, later) and build this milestone only; everything due before must still pass.
   The builder also gets the must-fix and should-fix findings the last milestone's review left open (between
   `<left open>` tags), to fix with this milestone or say why not.
3. **It stops and says why** on the request, once, after a milestone marked `listen`, before a milestone whose
   criterion redefines one of an earlier milestone's (the same `what`, other values), and while a must-fix is open
   after the review rounds. **An operator's `next-milestone`**, added after that comment, lets it go on (the
   dispatcher takes the label off); a label from before, or anyone else's, does not. `needs-human` or a red check
   holds it as any build. A spent budget is a stop no label lifts: comment and add `next-round` for a new spec.
4. Each milestone gets its own fixer tries and its own review rounds (`fix-N`, `review-fix` and `review-fix-2` are
   cleared when it is built). Commits carry `Factory-Milestone: m of N`; its job is `build-<n>-m<m>`
   (`build-<n>-r<k>-m<m>` in a later round). If the maintainer merged the pull request at a stop, the next
   milestone gets a branch `agent/<dir>-m<m>` and a new draft PR, with a raised `version`, as a round does.

A round that only fixes findings needs no approval: the review round (below) and CI's fixer run under the approval
of the work they fix, each milestone's included.

## The review round: findings become a fixer run

The reviewer measures before it judges: it may run the factory's own `check_module.py` and `hbsim.py` (this
checkout's copies, by their full paths) on the pull request's tree, and the PR's own `sim/` scripts with them. It
edits nothing. It gives back JSON, `{"checked": ..., "findings": [{"id", "where", "severity", "text"}]}`, severity
`must_fix`, `should_fix` or `question` (a question also with its `why`, `choices` and `default`, as triage's); the
dispatcher writes the posted review from it, with its verdict (no findings, findings to fix, or the maintainer's
decision). A review in plain Markdown is posted as it is and starts nothing; JSON that is not a review is not posted
(the status shows why).

On a factory job's own pull request, a review with a must fix, a should fix or a question starts **the review
round**, once per pull request and round or milestone (the label `review-fix`, added before anything is asked or
run, cleared when the next round or milestone is built onto the PR). A must fix still open in the review of its
fixer's commit starts **one more** (`review-fix-2`; `REVIEW_ROUNDS` in all): it asks no questions (they are the
maintainer's then) and its fixer gets that review's must-fix and should-fix findings and the operators' comments,
the answers among them. A should fix or a question alone starts no later round.

1. The review's questions (the first three) are asked on the pull request, as clarification questions: answers from
   operators and named answerers only, `defaults` takes the recommended ones, `awaiting-input` on the request. No
   agent runs while one is open; an answer that changes the spec waits for `agent-ready` again.
2. Then one fixer run gets the must-fix and should-fix findings and the answers (between `<review>` and `<answers>`
   tags), under the round's approval and budget like any fixer run: the review starts it, it never authorizes it.
   A finding about the pull request's description is the fixer's too: what follows a line
   `## The pull request's account` in its comment replaces the description's account (the dispatcher's table
   under it stays), with or without a change to the module.
3. Its change is committed, checked again here and pushed as the CI fixer's is. CI runs, and the reviewer reviews
   the new commit; that review is posted, and starts the next round if a must fix is still open and a round is
   left, else nothing more: "the review rounds are used", or "no must fix is left".

A fixer that changes nothing (the findings are wrong, or the answers asked for nothing) says why, without
`needs-human`. If the pull request moves while the questions wait, the round ends; if no fixer ran in it, the
`review-fix` label goes and the new commit's review may start it. CI's fixer keeps its own two tries.

## Jobs that survive a crash

- **Approval is bound to a spec.** The builder takes the TOML of the latest spec comment by an operator, and only
  if an operator added `agent-ready` *after* that comment's last edit. Edit an approved spec, and it must be
  approved again (remove and add `agent-ready`). The spec's SHA-256 is in `modules/<dir>/spec.toml`, in every
  commit's `Factory-Spec:` trailer and in the PR.
- **Reconciled before work.** For a request: an open or merged PR on `agent/<dir>` means done (the label and the
  issue comment are repaired if a crash lost them); a closed PR, or a branch not built from this spec for this
  request (or not pushed by this dispatcher), means `needs-human`; a branch this dispatcher pushed from this spec
  without a PR gets its PR, without a rebuild.
- **A plan, then attempts.** The planner runs once per approved spec (twice if its first run fails, then
  `needs-human`), under the build's approval and its budget: a plan costs what it costs out of the round's
  budget. The plan is kept in the job, so a crash after it does not pay for it again; a new spec gets a
  new plan. It needs no approval of its own: to stop a build after reading the plan, add `needs-human`. A builder
  attempt that fails leaves its `build/progress.md` and how it ended for the next attempt (two per spec).
- **Local state** (`~/.fm1-factory/jobs/`) keeps a built and verified commit, so a failure while pushing resumes at
  the push. `tools/factory.py jobs` lists them.
- **No force-push.** A new branch is pushed plainly (refused if it exists); the fixer's commit is a fast-forward of
  the commit it fixed (refused if anyone pushed meanwhile). Nothing is ever overwritten.
- **Bound to commits.** The fixer, the reviewer and `accept` act on a pull request's exact head, and only after the
  check ran on that commit; a review names its commit, and a new commit is reviewed again.
- **Attempts are counted before a run:** the builder's in its job file (at most 2 for a spec), the fixer's by adding
  `fix-1` / `fix-2` before the agent starts, the review rounds' by `review-fix` and `review-fix-2`. A crash still
  counts.

## Running it

On the Mac that runs the agents: signed in to `gh` as an operator (with `gh auth setup-git`, so git can push over
HTTPS) and to Claude Code, the operator allowlist in place, Docker running, the JieLi toolchain and fm1-live in
place, as for `tools/check_module.py`. Run it from a clean checkout of `main` that nobody works in: with changes in
it, nothing starts (a clone of its own, such as `~/.fm1-factory/trusted`, keeps your own work out of its way).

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

**Limits.** Each run: a time limit (`TIMEOUT_S`: triage 15 min, planner 15, reviewer 45 (it runs the check), fixer 45, builder 90; the agent is
killed with its whole process group) and a cost cap (`BUDGET_USD`, or the approved spec's `[budget]`). Each day:
the allowlist's `daily_usd`, else `FACTORY_DAILY_USD` (default $40). A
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
  files and texts shaped like a credential are refused; a secret in another shape (a private file's contents, say)
  could still be copied into a module file or a comment.
  Keep the factory's Mac account free of secrets it does not need, or run the factory under a user of its own.
- **Claude Code's own rules.** That an allowed `Bash(...)` prefix cannot be widened (`;`, `&&`, `$(...)`), that
  `Edit(//path/**)` holds edits to that path, and that an added directory's settings and `CLAUDE.md` do not apply,
  are Claude Code's permission checks, as its documentation gives them (read on 5 December 2026; not tried with a
  live agent here). The dispatcher does not repeat them; what it checks itself is the sandbox afterwards, and that
  the trusted checkout is clean and unmoved before it judges. A change elsewhere in the home directory would not be
  seen; fm1-dock's tree is read-only and made fresh for each check.
- **The compiler.** A module's `cflags` reach the JieLi clang (in fm1-dock's build container, which mounts its trees
  writable). A flag that loads a plugin would need a binary file, which the sandbox rules refuse to import, but it
  could still run during the agent's own check of its sandbox.
- **One Mac.** Job files are local, and they are what marks a PR as the factory's own job (the commits it pushed).
  A second Mac, or a lost `~/.fm1-factory/jobs/`, sees the factory's PRs as outside PRs: no fixer, and a review
  only with `authorize`. A branch without a PR that this Mac did not record pushing goes to `needs-human`.
- **Operators are trusted with their account.** Authorization proves a GitHub login, not a person: someone holding
  an operator's token, or a stolen session, is that operator. The dispatcher's own `gh` login must be an operator,
  since it posts and pushes in that name.
- **What a review reads.** An authorized review reads the PR's description and diff as written by its author; they
  reach the agent as data between tags, and the reviewer can only comment, but they are not the operator's words.
- **The device.** Every check is on this computer or in fm1-emu. Nothing is known about a module on an FM-1 until
  `factory/hardware` says a person played it there.
