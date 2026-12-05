# fm1-dock-mf: the module factory

Where synth modules for [fm1-dock](https://github.com/joakimeriksson/fm1-dock) are asked for, built and ported, by
people and by agents, and checked without an FM-1. Everything happens here; fm1-dock uses what is built here, and
the factory takes no work from it and writes nothing to it. Plan: *FM-1 Module Factory — Plan* (4 Dec 2026).

- `modules/`: the workshop. Each module is a directory that builds with fm1-dock's tools into a `.dock`.
- `tools/check_module.py NAME`: is it ready? Build and size, the harness under the sanitizers, fm1-emu
  ([CLAUDE.md](CLAUDE.md) has every check). CI runs it on every pull request here that touches a module.
- `agents/` and `tools/factory.py`: the triage, planner, builder, fixer and reviewer agents, run as headless Claude Code on a
  maintainer's Mac ([agents/README.md](agents/README.md)). Requests are issues here, labelled `module-request`; the maintainer approves a spec with `agent-ready`, and listens before merging. To improve a module, comment on the same issue and add `next-round`: the next round's spec (with its own `[budget]`) is approved the same way.

```sh
export FM1_DOCK=~/work/fm1-dock               # a checkout of fm1-dock
tools/check_module.py --dock sine             # one of fm1-dock's modules
tools/check_module.py pebble                  # one of the factory's
python3 tests/broken/expect.py                # the checks still catch what they must
python3 -m unittest discover -s tests/factory # the dispatcher's orchestration (no GitHub, no agents)
python3 tests/factory/demo.py                 # a MOCKED end-to-end run
```

GPL-3.0-only, as fm1-dock. `sdk/host/hb_host_sim.c` grew from fm1-klingklang's `tests/kk_host.c`.
