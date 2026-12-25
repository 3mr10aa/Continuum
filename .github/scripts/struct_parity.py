"""The two geom.rs files must not drift apart field by field, and the gap must only shrink.

`shell-slint/src/core/geom.rs` is the crate CI compiles and the app ships. `shell/src/geom.rs`
(proto-iced) is a second geometry module in the same repository, and nothing builds it: on 24
December `Opening` there had been missing `station_mm` and `host_type` for a day, and the only
reason anyone found out was that the live crate's own tests failed to compile.

So this check holds the known gaps in a list, and fails on any gap that is not in it - and on any
listed gap that has closed, so the list can only get shorter. A struct that gains a field in the
live crate and not in the other is a named failure with the file and the field, in seconds,
instead of a build that dies ten minutes later somewhere else.

Usage: python3 .github/scripts/struct_parity.py [repo-root]

The rule this cost a run to learn: a check that finds declarations by splitting on a keyword
must strip comments and string literals first, or it measures prose and calls the difference
code. This one read "and they are not hidden:" and "measured from its end: both produce" out of
two doc comments and reported `Model.hidden` and `Opening.end` as fields the other tree was
missing - four of the sixteen known gaps were that artefact, and the shell was asked to invent
two fields that do not exist. Strip first, then parse. The same rule applies to every script in
this folder that reads source by pattern.
"""
from __future__ import annotations

import os
import re
import sys

LIVE = "shell-slint/src/core/geom.rs"
OTHER = "shell/src/geom.rs"

# What is known to be missing in the module nothing compiles, recorded 24 December 2026.
# Adding a line here is a decision; the check refuses anything it was not told about.
#
# THE DEBT'S FATE IS A DECISION OWED, NOT A DEFAULT: `shell/` (proto-iced) is built by nothing
# and shipped by nothing. Three ways out, and only Amr picks one - delete the crate, generate its
# geom.rs from the live one, or build it in CI. Until he does, this list holds the debt visible
# and forbids it growing; when he does, the list shrinks to nothing and the check keeps it there.
KNOWN = {
    ("Model", "curved_walls"), ("Model", "facades"),
    ("Model", "recogniser_rejected"), ("Model", "storeys"),
    ("Opening", "host_type"), ("Opening", "station_mm"),
    ("PlanShape", "closed"),
    ("Scene", "quad_face"), ("Scene", "quad_ids"),
    ("Scene", "refusals"), ("Scene", "regions"), ("Scene", "warnings"),
}


def structs(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    # A doc comment is not a declaration. The scan below reads `name:` anywhere inside the
    # braces, so "and they are not hidden:" in the walls_unqualified doc became a field called
    # `hidden`, and "from its end: both produce" in the centre doc became `end`. On 25 December
    # that failed a tree for two fields that do not exist, and the shell was asked to invent
    # them. Comments go before anything is parsed.
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    found = {}
    for match in re.finditer(r"pub struct (\w+)\s*\{([^}]*)\}", text, re.S):
        found[match.group(1)] = set(f.group(1) for f in re.finditer(r"(?:pub\s+)?(\w+)\s*:", match.group(2)))
    return found


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    live_path, other_path = os.path.join(root, LIVE), os.path.join(root, OTHER)
    for path in (live_path, other_path):
        if not os.path.exists(path):
            print(f"STRUCT PARITY: {path} is named here and is not in the tree", file=sys.stderr)
            return 1
    live, other = structs(live_path), structs(other_path)
    problems = []
    seen = set()
    for name in sorted(set(live) & set(other)):
        for field in sorted(live[name] - other[name]):
            seen.add((name, field))
            if (name, field) not in KNOWN:
                problems.append(f"{name}.{field} is in {LIVE} and not in {OTHER}: "
                                f"the live struct gained a field the other one does not have")
    for name, field in sorted(KNOWN - seen):
        problems.append(f"{name}.{field} is listed as a known gap and is no longer one: "
                        f"remove the line, the list only gets shorter")
    for line in problems:
        print(f"STRUCT PARITY FAILED: {line}", file=sys.stderr)
    if problems:
        return 1
    print(f"struct parity: {len(seen)} known gap(s) between {LIVE} and {OTHER}, none new")
    return 0


if __name__ == "__main__":
    sys.exit(main())
