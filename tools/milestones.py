# SPDX-License-Identifier: GPL-3.0-only
"""Milestones: an approved spec may list its rounds in order, built one after another under its one approval.

    [[milestones]]
    name = "voices"                    # lowercase letters, digits, - and _ (up to 24)
    what = "kick, snare, clap and hats, played over MIDI"
    listen = true                      # optional: the factory stops after it, for the maintainer to listen

Each [[accept]] and [[targets]] may name the milestone it is due from (milestone = "voices"); one that names none is
due from the first. The dispatcher (tools/factory.py) writes the milestone being built into spec.toml's header, outside
the approved TOML and its SHA-256:

    # milestone: 2 of 4, kit

and the check (tools/check_module.py) holds the module to the criteria due by then; a spec.toml with milestones and
no such line is held to all of them. Plain functions on the parsed spec: no I/O, no imports beyond re."""
import re

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
LINE = re.compile(r"^# milestone: (\d+) of (\d+), ([a-z0-9_-]+)\s*$", re.MULTILINE)
MAX = 8
KEYS = {"name", "what", "listen"}


def problem(spec):
    """why a spec's [[milestones]], and the milestone each criterion names, cannot be used; None when they can (or
    when it has none)"""
    ms = spec.get("milestones")
    if ms is None:
        named = [x for t in ("accept", "targets") for x in spec.get(t, []) if isinstance(x, dict) and "milestone" in x]
        return f"{len(named)} criteria name a milestone, but the spec lists no [[milestones]]" if named else None
    if not isinstance(ms, list) or not 1 <= len(ms) <= MAX:
        return f"[[milestones]]: 1 to {MAX} of them"
    names = []
    for i, m in enumerate(ms):
        if not isinstance(m, dict) or set(m) - KEYS:
            return f"[[milestones]] {i + 1}: name, what and listen only"
        if not isinstance(m.get("name"), str) or not NAME.fullmatch(m["name"]):
            return f"[[milestones]] {i + 1}: name: lowercase letters, digits, - and _, up to 24"
        if not isinstance(m.get("what"), str) or not m["what"].strip():
            return f"[[milestones]] {m['name']}: what: what this milestone builds"
        if not isinstance(m.get("listen", False), bool):
            return f"[[milestones]] {m['name']}: listen: true or false"
        names.append(m["name"])
    if len(set(names)) != len(names):
        return "[[milestones]]: each name once"
    for t in ("accept", "targets"):
        for i, x in enumerate(spec.get(t, [])):
            if isinstance(x, dict) and "milestone" in x and x["milestone"] not in names:
                return (f"[[{t}]] {i + 1} ({x.get('what') or x.get('kind')}): milestone {x['milestone']!r} is not one "
                        f"of {', '.join(names)}")
    return None


def listed(spec):
    """the spec's milestones (a list, maybe empty); call problem() first"""
    return list(spec.get("milestones") or [])


def due_from(spec, item):
    """the 1-based milestone a criterion is due from: the one it names, else the first"""
    names = [m["name"] for m in listed(spec)]
    return names.index(item["milestone"]) + 1 if item.get("milestone") in names else 1


def header(spec, k):
    """spec.toml's header line for milestone k (1-based), or '' for a spec without milestones"""
    ms = listed(spec)
    return f"# milestone: {k} of {len(ms)}, {ms[k - 1]['name']}\n" if ms else ""


def now(spec, text):
    """the milestone spec.toml's header names (1-based), the last if it names none, None for a spec without
    milestones. ValueError: the milestones, or the header, do not fit"""
    why = problem(spec)
    if why:
        raise ValueError(why)
    ms = listed(spec)
    if not ms:
        return None
    head = LINE.search(text.split("\n[", 1)[0])         # the header: before the TOML's first table
    if not head:
        return len(ms)
    k, of, name = int(head[1]), int(head[2]), head[3]
    if of != len(ms) or not 1 <= k <= of or ms[k - 1]["name"] != name:
        raise ValueError(f"spec.toml's header says milestone {k} of {of}, {name}; its [[milestones]] do not")
    return k


def due(spec, k):
    """the [[accept]] criteria due at milestone k (all of them for a spec without milestones)"""
    acc = spec.get("accept", [])
    return [a for a in acc if due_from(spec, a) <= k] if listed(spec) and k else list(acc)


def ident(item):
    """what a criterion is about: its what, else its kind and note"""
    return str(item.get("what") or f"{item.get('kind')} {item.get('note')}").strip().lower()


def changes(spec, k):
    """the criteria of milestone k that redefine one of an earlier milestone's (the same what, other values):
    [(what, the earlier milestone's name)]"""
    ms = listed(spec)
    out = []
    for t in ("accept", "targets"):
        items = [x for x in spec.get(t, []) if isinstance(x, dict)]
        early = {ident(x): x for x in items if due_from(spec, x) < k}
        for x in items:
            if due_from(spec, x) == k and ident(x) in early:
                e = early[ident(x)]
                if {a: b for a, b in x.items() if a != "milestone"} != {a: b for a, b in e.items() if a != "milestone"}:
                    out.append((x.get("what") or ident(x), ms[due_from(spec, e) - 1]["name"]))
    return out
