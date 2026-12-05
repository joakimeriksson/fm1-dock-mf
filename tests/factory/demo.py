#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A MOCKED DEMONSTRATION of the factory's whole path, deterministic: a request, its spec, approval, a plan, a build that
fails its check, a crash while publishing and the recovery, CI red, the fixer's repair, CI green, a review, and the
maintainer's listening verdict on the exact commit. tools/factory.py runs for real; GitHub, Claude Code, the module
check, CI and launchd are fakes (tests/factory/fakes.py); git runs for real on local bare repositories.

No GitHub, no agent, no money, no toolchain, no hardware: what it shows is the orchestration, not a module.

  python3 tests/factory/demo.py        exit 0 if every step came out as it must"""
import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from fakes import BUGGY, GOOD, args, builder_writes, factory  # noqa: E402

F, D = factory.FACTORY_REPO, factory.DOCK_REPO
STEPS = []


def step(what, ok, detail=""):
    STEPS.append(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {what}" + (f"\n       {detail}" if detail else ""))


def quiet(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a)
        except fakes.Injected as e:
            return f"crashed: {e}"
    return buf.getvalue()


def main():
    print("MOCKED DEMONSTRATION: fake GitHub, fake agents, fake check and CI, real git. Nothing is posted, no agent "
          "runs, nothing is spent.\n")
    w = fakes.World()
    factory.update_status(open=True, since="demo")

    iss = w.request(approve=False)
    iss["comments"].clear()
    w.agents["triage"] = lambda box, p: ({"result": f"## Draft spec\n```toml\n{fakes.SPEC_TOML}```\n",
                                          "total_cost_usd": 0.40, "num_turns": 9}, "ok")
    quiet(factory.do_triage, 7, args())
    step("1. triage drafts a spec on the request (#7, an issue in the factory)", "triaged" in iss["labels"] and
         any(factory.SPEC_MARK in c["body"] for c in iss["comments"]))

    w.advance(minutes=30)
    w.label(7, "agent-ready", "mallory")                    # someone who is not an operator
    quiet(factory.do_builder, 7, args())
    step("2. agent-ready added by someone who is not an operator starts nothing", len(w.agent_calls) == 1)
    w.label(7, "agent-ready", "mallory", remove=True)
    w.label(7, "agent-ready", fakes.MAINTAINER)
    step("3. the operator approves it (agent-ready, after the spec's last edit)",
         bool(factory.authorized(factory.authorize_build, 7)))

    w.agents["builder"] = builder_writes(BUGGY, cost=1.40)
    w.fail_when(lambda a: a[:2] == ("pr", "create"))
    out = quiet(factory.do_builder, 7, args())
    step("4. the planner plans (PLAN.md, posted on the request); the builder follows it; the trusted check fails "
         "it; the push lands, then the dispatcher crashes before the PR",
         out.startswith("crashed") and w.head(F, "agent/tiny") and not w.factory_prs() and
         w.show(F, "agent/tiny", "modules/tiny/PLAN.md") == fakes.PLAN and
         any("factory:plan" in c["body"] for c in iss["comments"]))
    out = quiet(factory.do_builder, 7, args())
    prs = list(w.factory_prs().values())
    step("5. restarted: the branch is reconciled (built from this spec) and the PR opened, without a rebuild",
         len(prs) == 1 and len(w.agent_calls) == 3, f"{F}#{prs[0]['number']}, agent runs so far: "
         f"{len(w.agent_calls)} (triage, planner, builder)")
    n = prs[0]["number"]
    step("6. CI is red on the PR's commit", w.ci(F, "agent/tiny") == "failure")

    w.agents["fixer"] = builder_writes(GOOD, cost=0.90, result="The tuning was a semitone sharp; 440 Hz now.")
    sha_red = w.head(F, "agent/tiny")
    quiet(factory.do_fixer, n, args())
    sha_fix = w.head(F, "agent/tiny")
    step("7. the fixer (claimed fix-1 first) repairs it; a fast-forward push",
         "fix-1" in w.factory_prs()[n]["labels"] and sha_fix != sha_red,
         f"{sha_red[:7]} -> {sha_fix[:7]}")
    step("8. CI is green on the repaired commit", w.ci(F, "agent/tiny") == "success")

    w.agents["reviewer"] = lambda box, p: ({"result": "## Review\nNo findings.", "total_cost_usd": 0.3}, "ok")
    quiet(factory.do_reviewer, factory.find_reviewer({})[0], args())
    step("9. the reviewer reads that exact commit", any(factory.REVIEW_MARK.format(sha_fix) in c["body"]
                                                        for c in w.factory_prs()[n]["comments"]))

    quiet(factory.do_accept, n, args(listened=True, note="in tune, no clicks"))
    step("10. the maintainer listens and records it on that commit (factory/listened)",
         w.status_of(sha_fix) == {"factory/listened": "success"})
    step("11. not played on an FM-1: factory/hardware stays unset", "factory/hardware" not in w.status_of(sha_fix))

    msg = fakes.run("git", "-C", w.bare[F], "log", "--format=%h %s%n%(trailers:only)", "main..agent/tiny")
    print("\nThe branch, with what binds it to the request and the spec:\n" +
          "\n".join("    " + ln for ln in msg.strip().splitlines() if ln.strip()))
    spent = sum(r.get("cost_usd") or 0 for r in factory.ledger_rows() if r.get("phase") == "end")
    print(f"\nLedger: {len([r for r in factory.ledger_rows() if r.get('phase') == 'end'])} agent runs, "
          f"${spent:.2f} (fake costs)\n\nThe status issue would now say:\n" +
          "\n".join("    " + ln for ln in factory.status_body(factory.read_status()).splitlines()[:9]))
    print(f"\n{sum(STEPS)} of {len(STEPS)} steps as they must be (MOCKED)")
    sys.exit(0 if all(STEPS) else 1)


if __name__ == "__main__":
    main()
