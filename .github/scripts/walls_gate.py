"""A walled drawing must come back with walls, and the gate reads the count.

`example_2000.dwg` is the table case: a drawing of a table, read correctly as holding no walls.
A gate that only ever sees a table cannot tell "the reader counts walls" from "the reader counts
nothing", and on 26 December it went green while the reader answered with no walls at all.

`synthetic-plan-187.dxf` is the walled case, made by `ci/drawings/make_synthetic_plan.py`:
187 walls, 109 openings, no rooms. The gate asks the same call the page asks
(`core_geometry.read_drawing`), requires `walls > 0` on it, and prints all three numbers so a
frame that disagrees can be read against the file's own census instead of against a sentence.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dxf", required=True, help="the walled drawing the gate requires walls on")
    ap.add_argument("--payload", default="", help="the payload's own python folder, put first on sys.path")
    ap.add_argument("--min-walls", type=int, default=1)
    args = ap.parse_args()

    if args.payload:
        sys.path.insert(0, args.payload)
    try:
        from continuum_mcp.core_geometry import read_drawing
    except Exception as exc:  # noqa: BLE001 - a missing reader is the failure, named
        print(f"WALLS GATE FAILED: the reader could not be imported from {args.payload or sys.path[0]!r}: {exc}")
        return 1

    path = Path(args.dxf)
    if not path.is_file():
        print(f"WALLS GATE FAILED: there is no drawing at {path}, and a gate that skips its own file proves nothing")
        return 1

    try:
        answer = read_drawing(str(path))
    except Exception as exc:  # noqa: BLE001 - a refusal is the finding
        print(f"WALLS GATE FAILED: {path.name} was not read: {type(exc).__name__}: {exc}")
        return 1

    # The page's own answer carries the counts at the top level (`counts`), not inside a
    # `check` envelope. Read there, and read `check` only if a later shape adds one - the first
    # draft of this gate looked for `check` and reported 0 walls for a drawing that read 187,
    # which is a gate lying about a file rather than a file that failed.
    counts = answer.get("counts") or {}
    check = answer.get("check") or counts
    walls = int(check.get("walls") or 0)
    openings = int(check.get("openings") or 0)
    columns = int(check.get("columns") or 0)
    stairs = int(check.get("stairs") or 0)
    rooms = int(counts.get("rooms") or 0)
    print(f"walls gate: {path.name}: walls={walls} openings={openings} columns={columns} "
          f"stairs={stairs} rooms={rooms} kind={answer.get('kind')!r} source={path}")
    print("walls gate: the reader's own counts, printed as JSON for the log: "
          + json.dumps({"walls": walls, "openings": openings, "columns": columns,
                        "stairs": stairs, "rooms": rooms}, ensure_ascii=False))

    if walls < args.min_walls:
        print(f"WALLS GATE FAILED: {path.name} is a walled plan and the reader answered {walls} walls "
              f"(at least {args.min_walls} is required). The table case proves the reader can read a "
              f"file; this case is the one that proves it counts walls.")
        return 1
    print(f"WALLS GATE PASSED: {path.name} came back with {walls} walls on the same call the page makes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
