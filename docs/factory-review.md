# fm1-dock-mf review: from module check to autonomous factory

Reviewed at `67b3de4` (5 Dec 2026). Status against `main` at `a02d053` added the same day. An outside review, written with Claude Code.

## Status at a02d053

Three commits landed after the review was written (`94d8a12`, `bbbab64`, `abb07a0`), and pull request #5 (deny-by-default authorization) is open. Together they close most of tier 1 of the ranked list. This section says what is closed, what is open and what is new. Everything after it is the review as written: its `file:line` references are to `67b3de4`, the ones in this section are to `a02d053`.

How each claim here was established: **read** means read in the code at `a02d053`; **measured** means a command given here. No live agent was run, nothing was written to GitHub, and nothing was played on an FM-1.

### Closed (read)

| Finding in the review | How it was closed | Where |
| --- | --- | --- |
| The dispatcher judged a module with the agent's own copy of the check | The trusted checkout's `check_module.py` runs on a worktree the agent never saw, with a fresh fm1-dock tree | `factory.py:174-182`, `:958`, `:1047` |
| The whole branch was force-pushed, unread | The sandbox is compared with its export; only `modules/<dir>/`'s regular text files are imported; pushes are plain | `factory.py:521-596`, `:966`, `:1059` |
| Spec budgets were ignored | `[budgets]` for RAM, flash and the worst block fail the check | `check_module.py:264-282` |
| A hung agent stopped the factory | A time limit per role, the whole process group killed, a heartbeat, notifications | `factory.py:73`, `:134-161` |
| One failed `gh` call ended the tick | Each role's errors are caught and shown as the status's last problem | `factory.py:1270-1278` |
| A half-finished publish was rebuilt | Request, branch and pull requests are reconciled first; a verified commit survives a crash | `factory.py:849-873`, `:913-914` |
| Approval was not tied to the spec text | `agent-ready` must follow the spec comment's last edit; the SHA-256 is in `spec.toml` and the commit trailers | `factory.py:780-795` |
| No cost ceiling | `FACTORY_DAILY_USD`, counting unfinished runs at their cap | `factory.py:75`, `:297-311` |
| The dispatcher had no tests | `tests/factory/` and `factory.yml` | see *Measured* below |

### Partly closed (read)

| Finding | Done | Still open |
| --- | --- | --- |
| Agents can read any file the user can | The agent's environment holds no GitHub token; no MCP servers; no user settings | Bare `Read`, `Grep`, `Glob` and `ls`/`head`/`tail` on any path (`factory.py:698-702`); the agent is still the maintainer's macOS user. `agents/README.md` says so under *What is not enforced* |
| Builder and fixer can run any code | A sandbox without git; only the trusted checkout's two scripts, by full path; module code runs in Docker without network | Bare `Edit` and `Write` (`factory.py:700`); see new finding 4 |
| CI runs the pull request's own harness | An `agent/*` branch now carries only `modules/<dir>/`, because the dispatcher is its only writer | `check.yml:69-76` is unchanged: every other pull request is still judged by its own copy of the tools, and there is no guard job |
| A checked-out tree can configure the agent | Builder and fixer sandboxes are exported from commits the dispatcher made | The reviewer: see new finding 3 |
| People and agents share one identity | Commits carry a bot name (`factory.py:86`) | Pushes, comments and labels are still the maintainer's login. The fixer is told that every comment by that login is the maintainer's (`factory.py:1025`), which includes the reviewer agent's and its own |
| Spec targets are never measured | `[[accept]]` of kind `pitch` and `level` (`check_module.py:244-320`) | No envelope, spectrum, polyphony or panel targets; the pitch check has a false pass, new finding 1 |
| Review cost is open-ended | The daily ceiling applies | On `main` the reviewer still runs on any green module pull request in both repositories, forks included (`factory.py:1066-1079`). Pull request #5 closes this |
| The builder is a single run | Two attempts per spec; publishing resumes after a crash | The second attempt starts from an empty module directory and knows nothing of the first (`factory.py:923-925`); no progress file |
| Hardware results are not data | `accept --hardware` sets a commit status and a ledger line (`factory.py:1119-1142`) | No measured CPU figure comes back, so the 1.5-2x emulator ratio stays unmeasured |
| Records stay on one Mac | A pinned status issue | The ledger and the run logs are local |
| Rights are judged only by an agent | Binary, large and hidden files and credential-shaped strings are refused on import | No SPDX, licence or constant-table scan |
| fm1-dock and the toolchain float | `report.json` records what was checked with what (`check_module.py:368`) | fm1-dock is still `main` (`check.yml:82`); the toolchain cache key has no hash (`check.yml:123`) |

### Open, unchanged (read)

- "Sounds" is still a peak of 64 of 32767 (`check_module.py:93`).
- CPU is still measured on the easy session: one key, one note, one chord (`check_module.py:83`).
- `sdk/scripts/behaviour.txt` still sends only notes and CC: no encoder, key, program change or bend.
- No lifecycle test (`hb_host_sim.c:376`, `:450`), no determinism or block-size check, no comparison of the host run with fm1-emu, no check of the screen, no effect harness.
- `tests/broken/` still has three modules and runs host-only (`tests/broken/expect.py:18`).
- Agents still cannot measure or see their module; the reviewer still only reads, and a must-fix on a green pull request still waits for the maintainer; triage still cannot verify a reference; nothing is carried from one run to the next.
- No eval for a prompt or model change: `factory.yml` runs on `agents/**`, but its tests use fake agents.
- Tiers 3 and 4 of the ranked list (planner, evaluator with held-out checks, benchmark, preview page, published metrics) are untouched.

### New at a02d053

1. **The pitch check passes a note an octave too high (measured).** `pitch()` looks for the best autocorrelation within a semitone of the target lag (`check_module.py:330`). A tone at twice or three times the target frequency repeats at that lag too, so it scores 1.00 there. From the repository's root:

   ```sh
   FM1_DOCK=~/work/fm1-dock python3 - <<'EOF'
   import sys, math
   sys.path.insert(0, "tools")
   import check_module as cm
   R = cm.HB_RATE
   for hz in (440, 880, 1320):
       seg = [int(8000 * math.sin(2 * math.pi * hz * i / R)) for i in range(int(0.8 * R))]
       f, corr, edge = cm.pitch(seg, 440.0)
       print(f"{hz} Hz played, 440 Hz asked: measured {f:.2f} Hz, correlation {corr:.2f}, edge {edge}")
   EOF
   ```

   All three lines print `measured 440.00 Hz, correlation 1.00, edge False`, so `kind = "pitch"` passes each (Python 3.13, Linux). An octave too low does fail. Fix: also require the correlation at half and at a third of the lag to be clearly lower, or take the fundamental from a spectrum; then add a module to `tests/broken/` that plays an octave up.
2. **Text an agent returns is posted without the credential scan (read).** `inspect()` applies `SECRET` to module files only. The triage draft (`factory.py:826`), the pull request's title and body (`:882-883`, `:953`), the fixer's comment (`:1061`) and the review (`:1109`) are posted as returned. With file reads unconfined, that is the remaining way out for a key or a private file: an issue steers triage, triage reads the file, the dispatcher posts it on fm1-dock. Fix: scan and cap every text before posting; the real fix is the separate user below.
3. **The reviewer loads the pull request's own project settings (read).** `--setting-sources project` (`factory.py:126`) keeps the user's settings out, but project settings are the ones in the working directory, and the reviewer's working directory is an export of the pull request's head (`factory.py:1100-1101`). A `CLAUDE.md` or `.claude/settings.json` (hooks included) in that tree would then apply to the run. Whether a headless run executes such hooks without asking is worth one test; Claude Code's headless documentation, as read on 5 Dec, says it does. Fix: run the reviewer from an export of `main` and give it the pull request's tree as a second, read-only directory. Pull request #5 narrows who can reach the reviewer, but an authorized head is still a tree someone else wrote.
4. **The trusted checkout is writable by the agent's user, and nothing checks it is clean (read).** The boundary "only the trusted scripts run" holds if Claude Code keeps a bare `Edit` inside the working directories. Its permissions documentation, as read on 5 Dec, says a bare `Edit` rule is not limited to them. If so, an agent can change `tools/check_module.py` in the trusted checkout, which it may then run, and which `_verify` runs afterwards. Worth one dry-run trial that asks the builder to append a line to a file there. Fix: path-scoped rules (`Edit(/modules/<dir>/**)`, `Write(/modules/<dir>/**)`), and before each `_verify` refuse a trusted checkout that is dirty or not at the expected commit.
5. **A failing fm1-dock query hides the factory's own reviews (read).** `find_reviewer` collects from both repositories and returns at the end (`factory.py:1066-1079`). fm1-dock's `main` (`c65beeb`) has no `module-check.yml`, so with a module pull request open there `check_run` raises, and the reviews already found for this repository are lost with it. The tick goes on, the problem is shown; the reviewer never runs. `gh`'s exit status for an unknown workflow was not run here. Fix: catch per repository, and treat a missing workflow as no run.
6. **The new checks have no broken module.** Nothing in `tests/broken/` fails for a pitch, a level or a budget, so finding 1 went unnoticed and the next one will too.

### Measured

- `python3 -m unittest discover -s tests/factory`: 43 tests, 42 pass (Python 3.13, a Linux container). `RealTimeout.test_kills_the_whole_group` fails there for a reason of the container's: the grandchild is killed, but the container's process 1 does not reap it, and `os.kill(pid, 0)` succeeds on a zombie (`/proc/<pid>/stat` shows state `Z`). Reading the state instead of signalling would make the test hold in any container.
- The pitch command above.

### What to do next

1. Review and merge pull request #5: it closes the reviewer's reach and binds every run to an operator.
2. Fix the pitch check and add one broken module per acceptance kind and budget (new findings 1 and 6). Small, and it protects everything built on `[[accept]]`.
3. Close the three ways around the boundary: scan posted text, path-scope `Edit` and `Write` and verify the trusted checkout, run the reviewer from `main` (new findings 2 to 4), and catch per repository in `find_reviewer` (5).
4. Run the factory under a macOS user of its own, or in a container, and post as a GitHub App. This is what makes file reads harmless, and it is the one tier-1 item no dispatcher change can replace.
5. A CI guard job for pull requests that touch the harness, and pins for fm1-dock and the toolchain (items 2 and 4 of the ranked list).
6. Then tier 2 as written: `tools/measure.py`, the stress session, soak, lifecycle and determinism, the effect harness; then tier 3.

---

*The review as written at `67b3de4` follows.*

## Verdict

fm1-dock-mf is a sound first version of a module check with four agents attached. It is not yet an autonomous factory, for three reasons: the check proves a module is safe but not that it matches its spec, the rules are prose that nothing enforces, and each agent gets one blind attempt.

**What is already right and should stay:**

- One command, `tools/check_module.py`, decides for people, agents and CI, and prints one line per check.
- Agents never talk to GitHub. The dispatcher reads, posts and pushes, and reruns the check itself instead of trusting the agent.
- Issue text is fenced as data; the builder starts only on a label whose event is checked.
- `tests/broken/` tests the check itself with modules broken on purpose.
- Actions and fm1-emu are pinned by commit; CI has a read-only token; every run has a budget and a ledger line.
- Claims must be marked measured, estimated or hardware-unverified.

**The three gaps:**

1. **The check does not read the spec.** `spec.toml` targets and budgets are never measured. A synth that plays the wrong pitch at three times its CPU budget passes, as long as it makes a sound and stops.
2. **The agents hold the maintainer's keys and their own exam.** They run as the maintainer's user and login, can read any file, can run any code through the scripts they are allowed to edit, and are judged by the copy of the check in their own branch.
3. **The loop is one shot and blind.** A builder gets one run, cannot measure or see what it made, sees every check it will be judged by, and leaves nothing behind for the next run.

Closing the first two takes about two weeks and should come before the factory handles a real request. The sections below give the evidence, the target design and a ranked list.

## Target design

The upgraded factory keeps today's flow and the two human decisions, and changes who can see and touch what: the builder works in a sandbox against visible checks, and is judged by a harness and a held-out set it cannot reach.

*(The target-loop diagram is not in this file. The list below says the same.)*

A pull request reaches the maintainer only after the trusted check and the evaluator both pass. Hardware reports and every miss feed back into the checks, so the same fault cannot pass twice.

What is new against today's loop:

- **Planner step.** The approved spec becomes numeric targets and an acceptance list before any code exists.
- **Builder sessions.** Several short runs in a credential-free sandbox, each continuing from git and a progress file, with tools to measure and look at the result.
- **Trusted CI check.** The harness, config and workflow come from `main`; only `modules/<dir>` comes from the pull request.
- **Evaluator.** Runs held-out scripts and its own adversarial ones, and reports a score against the spec.
- **Preview page.** Renders, spectrograms and the module itself, playable in fm1-emu's browser build.
- **Feedback.** A hardware report calibrates the emulator's CPU figure; each fault found later becomes a broken module or a held-out script.

## Trust and isolation

The factory's rules are written as prose for the agents to follow; almost none are enforced by the machine. The agents run as the maintainer's own user on the maintainer's Mac, with the maintainer's GitHub login, and the tool allowlist does not confine them. `agents/README.md` says a misled agent "can at worst draft a bad comment or a bad commit". That does not hold today.

| Finding | Evidence | Consequence | Fix |
| --- | --- | --- | --- |
| Agents can read any file the user can | Bare `Read`, `Grep`, `Glob` in `--allowedTools` (`factory.py:63-68`, `:194-195`) pre-approve paths outside the working directory ([permissions](https://code.claude.com/docs/en/permissions)); `ls`, `head`, `tail` run on any path | The triage agent reads issue text written by anyone, and its output is posted publicly (`factory.py:243`). An issue that steers it can have SSH keys or the `gh` token quoted in a comment | Run every agent in a container, VM or separate OS user that holds no credentials; set `blockReadsOutsideWorkingDirectories`; path-scoped `Read(...)` rules |
| Builder and fixer can run any code | They may edit any file (bare `Edit`, `Write`) and run `tools/check_module.py` and `tools/hbsim.py` from their own worktree (`factory.py:64-65`). Editing the script and running it is arbitrary code as the maintainer | A wrong turn or an injected instruction acts with the maintainer's keys | The same container; `Edit(/modules/<dir>/**)` only; deny `tools/`, `sdk/`, `config/`, `tests/`, `.github/`, `agents/`; enable the Bash sandbox with `failIfUnavailable` |
| The check that decides is the agent's own copy | `verify()` runs `tools/check_module.py` inside the agent's worktree (`factory.py:217-221`). CI on an `agent/*` pull request checks out and runs the pull request's own tools, config and workflow (`check.yml:69-76`) | An agent can weaken a gate in the same pull request that needs it, and both checks go green. "Never widen a gate" is enforced by nothing | CI takes `tools/`, `sdk/`, `config/` from `main` and only `modules/<dir>` from the pull request; a guard job fails an agent pull request that touches anything else; branch protection and CODEOWNERS on the harness |
| The whole branch is pushed | `git push -f … HEAD:refs/heads/agent/<dir>` (`factory.py:300`) with no look at what changed | Changes outside the module ride along | The dispatcher refuses a diff outside `modules/<dir>/` before it pushes |
| A checked-out tree can configure the agent | `claude -p` without `--bare` loads the tree's `CLAUDE.md` and runs hooks from its `.claude/settings.json` ([headless](https://code.claude.com/docs/en/headless)). The reviewer runs inside a checkout of the pull request's head (`factory.py:380`) | A pull request branch can instruct the reviewer, or run commands on the Mac through a hook | Run the reviewer from a trusted checkout of `main`; give it the pull request's files as data in a second, read-only directory |
| People and agents share one identity | Every comment, label and push uses the maintainer's `gh` login. `spec_of` accepts the triage agent's draft as "by the maintainer" (`factory.py:170-173`); the fixer is told the reviewer agent's comments are the maintainer's (`factory.py:341`) | The two human gates cannot be told apart from agent actions in the record | A GitHub App or bot account with rights only to comment, label and push `agent/*`; the maintainer's token stays off the agent machine |
| The allowlist is treated as a boundary | Claude Code's documentation says `Bash(...)` rules "aren't a security boundary" | The design leans on it | Treat the container as the boundary and the allowlist as a convenience |

The fix for the first, second and fifth rows is the same: run the agents on a machine or in a container that holds no credentials. A hosted CI runner is the simplest such place, since each job starts clean and holds only the secrets the workflow gives it. The dispatcher, which holds the GitHub credentials, stays outside and only moves text and branches in and out.

## What the check does not yet prove

`check_module.py` proves that a module builds, fits, does not crash, makes some sound and stops. It does not prove the module does what its spec says. An agent optimises for what is checked, so today a builder is rewarded for a safe module, not a correct one.

| Gap | Evidence | What gets through | Fix |
| --- | --- | --- | --- |
| Spec targets are never measured | `spec.toml` is not parsed by any tool; it is only pasted into agent prompts (`factory.py:339`, `:381`). Targets are free text ("440 Hz", "+-3 cents") | A synth that plays the wrong pitch, level or envelope | Make the spec executable: each target names a measurement, a script and numbers; a `fm1test` library runs them as check level 4 |
| Spec budgets are ignored | Pebble's spec says 15 % CPU, 8 KiB RAM, 16 KiB flash; the check applies one global 50 % gate and the 272 KiB file limit (`check_module.py:65`, `:68`) | A small synth that uses three times its budget | Read `[budgets]` and fail on them |
| "Sounds" means a peak of 64 of 32767 | `SOUNDS = 64` (`check_module.py:86`), about −54 dBFS | A click, or a note 40 dB too quiet | Level targets per spec; a default floor near −30 dBFS |
| CPU is measured on an easy session | fm1-emu plays one key, one note and a three-note chord for 5.6 s (`check_module.py:80-83`); the 16-note pile-up runs only on the host | A module that overruns at full polyphony or on its heaviest preset | A stress session in fm1-emu: spec polyphony, top octave, every preset |
| One patch, no controls | `behaviour.txt` sends notes, CC64 and CC123 only. The harness has encoder, key and button events but the script uses none; it has no pitch-bend command | Crashes and stuck notes on knob turns, program change, bend, aftertouch | A seeded random soak of MIDI and panel events under the sanitizers |
| No lifecycle test | The harness calls `init` once and `release` at the end (`hb_host_sim.c:375`, `:450`) | State that survives a module switch; settings and bank save/load bugs | `init → play → release → init` cycle; save and load round trip |
| No determinism or block-size check | Blocks are always 256 frames (`hb_host_sim.c:398`) | Uninitialised state, block-boundary clicks | Run twice and compare hashes; render at 256, 64 and 1 frames (fm1-esq's check) |
| Host and emulator are never compared | fm1-emu's audio is checked only for a peak in three windows | Code that behaves differently under JieLi clang than under gcc; the fixed-point UB warnings are waved through on this assumption | The same script on both; hashes must match (scintilla's and sid's rule) |
| The screen is captured, not checked | The emulator's final screen and the harness `shot` are saved as files | A blank or overflowing panel | Not blank; changes when a parameter changes; given to the evaluator as an image |
| Effects are not tested | "Effects … are built and sized only for now" (CLAUDE.md) | Any effect bug. The first pilot, FREEVERB, is an effect | Port fm1-dock's `fx_host.c` checks before the pilot |
| The check's own test is thin | Three broken modules, host only (`tests/broken/expect.py` runs `--no-emu`) | A check that silently stops catching slow, out-of-tune or over-budget modules | One broken module per check, including emulator-side ones (too slow, overrun) |
| Rights are judged only by an agent | The reviewer prompt looks for ROM-like tables and licences | A missed SPDX line, a ported file with the wrong licence | Deterministic scans in CI: SPDX headers, binary files, large constant tables, licence detection on new files |
| fm1-dock and the toolchain float | CI checks against fm1-dock `main` (`check.yml:40`, `:82`); the toolchain cache key has no hash (`:123`). Only fm1-emu is pinned (`:60`) | An fm1-dock change turns agent pull requests red, and the fixer is sent to fix a module that is not broken | Pin all three in one lock file; a scheduled pull request bumps them and runs every module |

## The agent loop and operations

The loop is one shot per role: a builder gets one run and one budget, a reviewer can only read, and nothing an agent learns survives its run. The dispatcher works when everything goes right and stops silently when something does not.

### The loop

| Finding | Evidence | Fix |
| --- | --- | --- |
| Agents cannot hear or see their module | The builder's shell allowlist is the check, `hbsim`, git and `ls`/`tail`/`head`/`wc` (`factory.py:64-67`). It gets pass or fail lines and `report.json` | A `tools/measure.py` it may run: pitch, level, envelope and spectrum as JSON, plus a spectrogram and the screen as PNG files it can open |
| The builder is a single run | One `claude -p` with `--no-session-persistence` and a $25 cap (`factory.py:49`, `:194`). No plan, no progress file, no resume | Milestones with a progress file in the module directory; later runs continue from git and that file; "unfinished" is a state of its own, not a job for the fixer |
| Reviewer findings go nowhere | The fixer starts only on red CI (`factory.py:314-321`). A "must fix" on a green pull request waits for the maintainer | One bounded revision round when the reviewer reports a must-fix |
| The reviewer only reads | Its tools are Read, Grep and Glob (`factory.py:68`). It cannot run a script to confirm a suspected bug | An evaluator that runs its own adversarial scripts through `hbsim` and attaches the failing script as evidence |
| Triage cannot check its references | Read-only tools, no web. The reference URL, commit and licence in a draft spec come from the model's memory | The dispatcher fetches linked sources; licence detection is a tool, and unverified fields are marked so |
| Nothing is learned between runs | No lessons file, no skills; `CLAUDE.md` is one 96-line page for all roles | Skills per topic (fixed-point DSP, panel and screen, porting); a retro step proposes edits as pull requests |
| No test of the factory itself | CI ignores `agents/`, `CLAUDE.md` and `tools/factory.py` (`check.yml:23-30`). A prompt or model change has an unknown effect | A small eval set of trial specs run on every prompt change; unit tests for the dispatcher with a fake `gh` |

### Operations

| Finding | Evidence | Fix |
| --- | --- | --- |
| A hung agent stops the factory | `subprocess.run` for `claude` has no timeout (`factory.py:200`); the tick holds the lock | A wall-clock limit per role; a heartbeat; a notice when anything goes to `needs-human` |
| One failed `gh` call ends the tick | `sh()` exits on any error (`factory.py:75-76`). `check_run` asks fm1-dock for `module-check.yml` (`:46`, `:164`), which fm1-dock does not have yet. An open fm1-dock pull request that touches `modules/` appears to stop every tick before the fixer and builder run | Catch errors per role and per item; treat a missing workflow as "no run" |
| A half-finished publish is rebuilt | If the push succeeds and `gh pr create` fails, no `agent-building` label is set (`factory.py:300-303`); the next tick starts the builder again | Look for an existing branch and pull request before spending a run |
| Review cost is open-ended | The reviewer runs on every new head commit of any module pull request in both repos, from any author, up to $3 each (`factory.py:358-371`). There is no daily or monthly cap | Review on a label or for known authors; one review per push burst; a global budget with a stop |
| Approval is not tied to the spec text | The builder takes the latest marked comment at build time (`factory.py:170-173`) | Store the comment id and a hash in `spec.toml`; refuse a spec edited after the label |
| Records stay on one Mac | Ledger and logs live in `~/.fm1-factory` (`factory.py:43`) | Publish the ledger and per-module metrics: first-pass rate, time to green, cost, edits after merge, faults found on hardware |
| Listening needs a download | Renders are a zip artifact on the CI run (`check.yml:163-171`) | A preview page per pull request: players, spectrograms, and the module playable in fm1-emu's browser build |
| Hardware results are not data | "Untested until played on an FM-1" is a sentence, not a record | A hardware report form: measured CPU %, faults; it sets `untested: false` and calibrates the emulator ratio |

## What recent factory work says, applied here

Teams that published results in 2026 agree on one point above all: agents deliver what is checked, not what was asked for, so the verifier sets the ceiling. fm1-dock-mf already follows several of their practices and is missing the two that matter most, held-out checks and mechanical enforcement.

| Practice | Who reports it | fm1-dock-mf today | Change |
| --- | --- | --- | --- |
| Keep the deciding checks hidden from the builder | [StrongDM](https://factory.strongdm.ai/) stores scenarios outside the codebase as a holdout set; [SpecBench](https://arxiv.org/abs/2605.21384) and [Building to the Test](https://arxiv.org/abs/2606.28430) measure agents saturating visible tests while missing the request | The builder sees, and can edit, every check | Held-out scripts and targets that only CI and the evaluator run; report a score, not just pass or fail |
| The verifier must be nearly perfect | [Anthropic's C compiler project](https://www.anthropic.com/engineering/building-c-compiler) used GCC as a known-good oracle | Oracles exist but are unused: reference code for ports, and fm1-dock's own 40 synths | Executable specs; reference renders; rebuild existing modules as a benchmark |
| Build a digital twin of what you cannot test against | StrongDM's Digital Twin Universe | fm1-emu is the twin. Its known error is CPU cost, 1.5–2× low | Calibrate it from hardware reports; gate on the calibrated figure |
| Separate the builder from a sceptical, calibrated evaluator | [Anthropic's harness design](https://www.anthropic.com/engineering/harness-design-long-running-apps): agents grade their own work too kindly, and an untuned evaluator talks itself into approving; [Veho](https://tech.shipveho.com/posts/eight-agents-software-factory/) found most blocking review findings did not cite the spec | The reviewer is separate but read-only and untuned | An evaluator that runs tests and judges against the spec; tune it on its past findings and track how many were real |
| Agree "done" before code is written | Harness design's sprint contracts; [GitHub Spec Kit](https://github.com/github/spec-kit) | The spec is approved first, which is right. Its targets are prose | The planner turns the spec into an acceptance list, every item failing, before the builder starts |
| One increment per session, with a progress file and a clean state | [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) | One run per module | Milestone sessions; the builder may mark items passed but never edit or remove them |
| Enforce rules by machine; make error messages carry the remedy | [OpenAI's harness engineering](https://openai.com/index/harness-engineering/); [Claude Code best practices](https://code.claude.com/docs/en/best-practices) | The Never list is prose. Check messages already name the cause, which is good | Path guards, command hooks and CI rules; each failure message says what to do next |
| Short agent-facing output; guidance as a map | OpenAI (an agent file of about 100 lines that points into docs); the C compiler project (print a few lines, log the rest) | Already good: one line per check, a 96-line `CLAUDE.md`, `hbsim` as the fast path | Keep it; move detail into skills |
| Isolate filesystem and network; keep credentials outside; treat issues as hostile | [Anthropic on sandboxing](https://www.anthropic.com/engineering/claude-code-sandboxing) and [containment](https://www.anthropic.com/engineering/how-we-contain-claude); Simon Willison's [lethal trifecta](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/) | Issue text is fenced as data, which is right. The agents still hold all three parts of the trifecta | The trust section's container and bot identity |
| Turn every miss into a permanent check | Veho made each review miss an eval case | `tests/broken/` is the right mechanism with three cases | Each hardware fault and each maintainer finding adds a broken module or a held-out script |
| Budget for decay | OpenAI runs recurring clean-up agents; [HumanLayer](https://github.com/humanlayer/advanced-context-engineering-for-coding-agents/blob/main/wsff.md) describes a lights-off factory rewritten after maintainability eroded | Nothing yet | A scheduled run rechecks every module against new fm1-dock and proposes shared code for duplicated engines |
| Remove harness parts that stop paying | Harness design: each component encodes an assumption about what the model cannot do; the full harness cost about 20 times a solo run | Four roles, value unmeasured | Record per role whether it changed the outcome; drop or merge roles that do not |

One counterweight: [LaunchDarkly](https://launchdarkly.com/blog/building-a-software-factory-on-our-scariest-code/) dropped agents checking agents in favour of human-gated phases. The two human gates in this factory are the part to keep.

## Ranked improvements

Do the first tier before the factory reads a real issue or runs unattended. Effort figures are estimates.

### 1. Safe and honest (days)

| # | Improvement | Why now | Effort |
| --- | --- | --- | --- |
| 1 | Run agents in a container or hosted CI job with no credentials; post as a GitHub App | Closes the file-read, code-execution and identity findings together | 2–3 days |
| 2 | CI takes the harness from `main`; a guard fails agent pull requests that touch anything outside `modules/<dir>`; the dispatcher checks the diff before pushing | Makes "never widen a gate" true | 1 day |
| 3 | Dispatcher: time limits, errors caught per item, missing workflow handled, existing branch reused, a global budget with a stop | The factory keeps running, and a bad day has a price cap | 1–2 days |
| 4 | Pin fm1-dock and the toolchain hash beside fm1-emu; scheduled bump | Red CI then means the module is wrong | half a day |

### 2. The check proves the spec (1–2 weeks)

| # | Improvement | Why | Effort |
| --- | --- | --- | --- |
| 5 | Executable `spec.toml`: numeric targets, each naming a measurement and a script; `fm1test` runs them; budgets enforced | The largest single gain: agents start building what was asked | 4–5 days |
| 6 | `tools/measure.py` for agents: numbers, spectrogram and screen as PNG | Gives the builder and evaluator ears and eyes | 1–2 days |
| 7 | Stress CPU session, seeded soak, lifecycle, determinism, host-against-emulator hash | Closes the false passes in the current gate | 3–4 days |
| 8 | Effect harness | Needed before the FREEVERB pilot | 1–2 days |
| 9 | One broken module per check, emulator-side ones included | Keeps the verifier trustworthy as it grows | 1–2 days |

### 3. An autonomous loop (2–3 weeks)

| # | Improvement | Why | Effort |
| --- | --- | --- | --- |
| 10 | Planner writes the acceptance list; builder works in milestone sessions with a progress file and can resume | Larger modules stop depending on one lucky run | 3–4 days |
| 11 | Evaluator with tools and a held-out set; reports a score; one revision round on a must-fix | The builder cannot fit to checks it never sees | 4–5 days |
| 12 | Factory benchmark: write specs from five existing fm1-dock synths, build them blind, score against the originals | Tells whether a prompt, model or harness change helped | 3 days, then per run |
| 13 | Per-role value record; published ledger and metrics | Shows which roles earn their cost | 1–2 days |

### 4. What makes it a factory people want to watch (ongoing)

| # | Improvement | Why |
| --- | --- | --- |
| 14 | A preview page per pull request with the module playable in fm1-emu's browser build, linked from the request issue | The person who asked for the module tests it before merge; listening takes one click |
| 15 | Hardware report form that sets `untested: false` and feeds measured CPU back into the gate | The emulator's known error shrinks with every module played |
| 16 | Reference-first ports: compile the reference on the host, render the same scripts, score the difference by level, spectrum and a perceptual distance | Ports get an oracle as strong as scintilla's |
| 17 | Two or three builders on the same spec with different approaches; the evaluator ranks, the maintainer hears the best | Suits original synths, where taste decides |
| 18 | A retro after each merged or abandoned module proposes skill and check changes as pull requests; a scheduled gardener rechecks old modules | The factory improves without anyone editing prompts by hand |
| 19 | A public status page: queue, modules in progress, pass rates, cost per module | Makes the factory legible to the community that files the requests |

## Decisions needed

- [ ] **Where the agents run.** Recommended: hosted CI jobs, which start clean and hold only the secrets given to them. Claude Code's GitHub Action accepts an API key or a subscription token from `claude setup-token`. Alternatives: a container on the Mac, or Claude Code cloud sessions.
- [ ] **The agents' identity.** A GitHub App (recommended) or a machine account.
- [ ] **Where held-out checks live.** A private repository that only CI and the evaluator read (recommended), or a directory the builder's sandbox cannot see.
- [ ] **The global budget.** A monthly cap and what happens when it is reached.
- [ ] **Public previews.** Whether pull request preview pages are public, so requesters can play a module before merge.
- [ ] **Merge stays human.** Recommended for every module. The alternative, auto-merge for effects above a score, is not worth the risk yet.

## Sources

Code reviewed: fm1-dock-mf at commit 67b3de4 (5 Dec 2026, three commits, `modules/` still empty), against fm1-dock c65beeb and fm1-emu 815d8da. No agent run has been observed; findings about agent behaviour come from reading `tools/factory.py` and Claude Code's documentation.

- StrongDM, [Software Factories And The Agentic Moment](https://factory.strongdm.ai/), 6 Feb 2026
- OpenAI, [Harness engineering: leveraging Codex in an agent-first world](https://openai.com/index/harness-engineering/), 11 Feb 2026
- Anthropic, [Building a C compiler with a team of parallel Claudes](https://www.anthropic.com/engineering/building-c-compiler), 5 Feb 2026
- Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents), 26 Nov 2025
- Anthropic, [Harness design for long-running application development](https://www.anthropic.com/engineering/harness-design-long-running-apps), 24 Mar 2026
- Anthropic, [Beyond permission prompts](https://www.anthropic.com/engineering/claude-code-sandboxing), 20 Oct 2025, and [How we contain Claude across products](https://www.anthropic.com/engineering/how-we-contain-claude), 25 May 2026
- Claude Code documentation: [permissions](https://code.claude.com/docs/en/permissions), [headless](https://code.claude.com/docs/en/headless), [sandboxing](https://code.claude.com/docs/en/sandboxing), [best practices](https://code.claude.com/docs/en/best-practices)
- Simon Willison, [The lethal trifecta for AI agents](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/), 16 Jun 2025, and [How StrongDM's AI team build serious software without even looking at the code](https://simonwillison.net/2026/Feb/7/software-factory/), 7 Feb 2026
- [SpecBench](https://arxiv.org/abs/2605.21384), arXiv 2605.21384, and [Building to the Test](https://arxiv.org/abs/2606.28430), arXiv 2606.28430
- Veho, [Inside veho.build](https://tech.shipveho.com/posts/eight-agents-software-factory/), Aug 2026
- LaunchDarkly, [Building a software factory on our scariest code](https://launchdarkly.com/blog/building-a-software-factory-on-our-scariest-code/), 3 Aug 2026
- HumanLayer, [Why Software Factories Fail](https://github.com/humanlayer/advanced-context-engineering-for-coding-agents/blob/main/wsff.md), undated
- GitHub, [Spec Kit](https://github.com/github/spec-kit)

Each page was opened during this review; their findings are paraphrased here, not quoted.
