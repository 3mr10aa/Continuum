#!/usr/bin/env python3
"""Fails the build if a raw-command tool or a caller-set verification comes back.

Three things were removed on purpose and must not return without a decision:

  * a tool that takes an arbitrary AutoCAD command line and queues it in the live session - that
    is arbitrary code execution on the person's desktop, and the only thing in front of it was a
    ticket the caller answered itself;
  * a tool that runs a caller-supplied script body through accoreconsole - the same capability,
    one step removed;
  * a verification whose thresholds the caller supplies, and a lesson a caller can mark verified.
    A check that can be told not to happen is not a check, and its answer still looks like one.

This runs against the generated tool surface and the package source, so it needs no dependencies
and no network. It is the part that stops the removal from being undone by the next person who
finds the capability convenient.
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "continuum_mcp"
SURFACE = PACKAGE / "programs" / "autodesk" / "surface.py"

FORBIDDEN_TOOLS = ("local_command", "autocad_run_script")
#: tool -> the parameter a caller must not be able to set
FORBIDDEN_PARAMS = {"model_verify": "rules", "lessons_record": "verified"}


def surface_functions(text: str) -> dict:
    """Each generated wrapper's body, keyed by tool name."""
    bodies, current, lines = {}, None, []
    for line in text.splitlines():
        match = re.match(r"def tool_([a-z0-9_]+)\(", line)
        if match:
            if current:
                bodies[current] = "\n".join(lines)
            current, lines = match.group(1), [line]
        elif current:
            lines.append(line)
    if current:
        bodies[current] = "\n".join(lines)
    return bodies


def main() -> int:
    problems = []

    if not SURFACE.exists():
        print(f"FAIL: no generated tool surface at {SURFACE}")
        return 1
    bodies = surface_functions(SURFACE.read_text(encoding="utf-8"))

    for name in FORBIDDEN_TOOLS:
        if name in bodies:
            problems.append(f"the tool surface still registers {name!r}")
    for tool, parameter in FORBIDDEN_PARAMS.items():
        body = bodies.get(tool)
        if body is None:
            problems.append(f"{tool!r} is missing from the tool surface")
            continue
        if re.search(r"['\"]%s['\"]\s*:" % re.escape(parameter), body):
            problems.append(f"{tool!r} still lets the caller set {parameter!r}")

    # Every write in the Autodesk program has to consult the plan gate. A write that reaches the
    # program without one is the defect this check exists to keep out.
    autodesk_gate = PACKAGE / "programs" / "autodesk" / "gate.py"
    gate_text = autodesk_gate.read_text(encoding="utf-8") if autodesk_gate.exists() else ""
    if "check_write_plan" not in gate_text:
        problems.append("programs/autodesk/gate.py no longer has a write-plan check")
    else:
        dispatch = gate_text[gate_text.index("def dispatch("):]
        if "check_write_plan(" not in dispatch.split("\ndef ")[0]:
            problems.append("the Autodesk dispatch no longer consults the plan gate for writes")

    for path in PACKAGE.rglob("*.py"):
        if "tests" in path.parts or path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in FORBIDDEN_TOOLS:
            if re.search(r"\b%s\b" % re.escape(name), text):
                problems.append(f"{path.relative_to(ROOT)} still mentions {name!r}")

    if problems:
        print("FAIL: a removed capability is back")
        for problem in problems:
            print("  - " + problem)
        print("\nRemoving these was a decision, not a cleanup: a caller-answered ticket is not "
              "approval, and a verification the caller configures is not a verification. If one "
              "of them is wanted back, it comes back as a local person typing into a prompt they "
              "can see, and it comes back with this check changed on purpose.")
        return 1

    print(f"tool surface: {len(bodies)} tools, none of them a raw-command or script runner")
    print("verification: model_verify takes no rules, lessons_record takes no verified flag")
    print("writes: the Autodesk dispatch consults the plan gate before it asks anything")
    return 0


if __name__ == "__main__":
    sys.exit(main())
