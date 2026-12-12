#!/usr/bin/env python3
"""Grant, and look at, what the Autodesk program is allowed to write.

The write key is the ceiling: which tools may write, and to which targets. Nothing on the MCP
surface can write it - a caller that could grant its own ceiling would have no ceiling - so this
is a local command, run by the person at the machine:

    python -m continuum_mcp.programs.autodesk.grant --list
    python -m continuum_mcp.programs.autodesk.grant --allow local_draw_model,model_to_dxf --targets "C:\\work"
    python -m continuum_mcp.programs.autodesk.grant --revoke local_draw_model

The key lives in the program's home (AUTODESK_MCP_HOME, or the application's data directory) as
key.json, in the same shape the drawing server's gate reads: commands, targets, max_steps.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from ...drawing import plan_gate
from . import AUTODESK_TOOLS


def home() -> str:
    configured = os.environ.get("AUTODESK_MCP_HOME")
    if configured:
        return configured
    base = os.environ.get("CONTINUUM_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".continuum")
    return os.path.join(base, "autodesk")


def show(path: str) -> int:
    key = plan_gate().load_key(path)
    if key is None:
        print(f"nothing is allowed to write: no key at {path}")
        print("Every write from the Autodesk program will be refused OUTSIDE_KEY until one exists.")
        return 0
    print(f"key: {path}")
    print("  commands: " + (", ".join(key.get("commands") or []) or "(none)"))
    print("  targets:  " + (", ".join(key.get("targets") or []) or "(none)"))
    print("  max_steps: " + str(key.get("max_steps")))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", default=None, help="the program's home directory")
    parser.add_argument("--list", action="store_true", help="show what is allowed right now")
    parser.add_argument("--allow", default="", help="comma-separated tool names to allow")
    parser.add_argument("--targets", default="", help="comma-separated target paths; * for any")
    parser.add_argument("--revoke", default="", help="comma-separated tool names to withdraw")
    parser.add_argument("--max-steps", type=int, default=None)
    args = parser.parse_args(argv)

    path = args.home or home()
    os.makedirs(path, exist_ok=True)
    gate = plan_gate()

    if args.list or (not args.allow and not args.revoke):
        return show(path)

    wanted = [one.strip() for one in args.allow.split(",") if one.strip()]
    unknown = [one for one in wanted if one not in AUTODESK_TOOLS]
    if unknown:
        print("not a tool in this program: " + ", ".join(unknown))
        return 2
    reads = [one for one in wanted if AUTODESK_TOOLS.get(one) != "mutate"]
    if reads:
        print("these do not write, so they need no grant: " + ", ".join(reads))
        return 2

    if args.revoke:
        for one in [item.strip() for item in args.revoke.split(",") if item.strip()]:
            gate.revoke_key(path, one)
        print("revoked: " + args.revoke)

    if wanted:
        targets = [item.strip() for item in args.targets.split(",") if item.strip()]
        gate.write_key(path, wanted, targets=targets or None, max_steps=args.max_steps)
        print("granted: " + ", ".join(wanted) + (" to " + ", ".join(targets) if targets else " (any target)"))

    return show(path)


if __name__ == "__main__":
    sys.exit(main())
