"""Two readers on one drawing, type by type, with the difference named.

Ours is `continuum_mcp.core_geometry.read_drawing`; theirs is the vendored engine in
`tools/engine_reader/`, imported unmodified. Neither is trusted over the other: a type one
reader reads and the other does not is a defect in whichever side is lower, and the table
says which side that is instead of which reader is "better".

Usage:
    python3 tools/compare_readers.py FILE [FILE ...] [--json OUT]
"""
import collections
import json
import sys
import time

sys.path.insert(0, "/workspace/ua/engine")
sys.path.insert(0, "/workspace/ua/tools/engine_reader/src")

from continuum_mcp.core_geometry import read_drawing  # noqa: E402

#: Their kind names to ours, so a row is one type and not two spellings of it.
THEIRS = {"EntityKind.LINE": "LINE", "EntityKind.POLYLINE": "LWPOLYLINE", "EntityKind.TEXT": "TEXT",
          "EntityKind.POINT": "POINT", "EntityKind.DIMENSION": "DIMENSION", "EntityKind.HATCH": "HATCH",
          "EntityKind.ARC": "ARC", "EntityKind.CIRCLE": "CIRCLE", "EntityKind.SOLID": "SOLID",
          "EntityKind.UNKNOWN": "UNKNOWN", "EntityKind.ELLIPSE": "ELLIPSE", "EntityKind.SPLINE": "SPLINE",
          "EntityKind.LEADER": "LEADER"}


def ours(path):
    started = time.time()
    model = read_drawing(path)["model"]
    ledger = model["ledger"]
    types = {name: entry["read"] for name, entry in (ledger.get("record_types") or {}).items()}
    return {"seconds": round(time.time() - started, 3), "primitives": model["counts"]["primitives"],
            "solids": model["counts"].get("solids"), "types": types,
            "unread": ledger.get("unread_types") or {}, "complete": ledger.get("complete")}


def theirs(path):
    from continuum_engine.ingest.dxf_reader import read_dxf

    started = time.time()
    doc = read_dxf(path)
    counts = collections.Counter()
    for entity in doc.entities:
        name = str(getattr(entity, "kind", ""))
        counts[THEIRS.get(name, name.split(".")[-1])] += 1
    return {"seconds": round(time.time() - started, 3), "entities": len(doc.entities),
            "types": dict(counts), "warnings": len(doc.warnings)}


def main(paths):
    rows = []
    for path in paths:
        mine, other = ours(path), theirs(path)
        names = sorted(set(mine["types"]) | set(other["types"]))
        diff = {name: {"ours": mine["types"].get(name, 0), "theirs": other["types"].get(name, 0),
                       "delta": mine["types"].get(name, 0) - other["types"].get(name, 0)}
                for name in names}
        rows.append({"file": path.rsplit("/", 1)[-1], "ours": mine, "theirs": other, "diff": diff})
        print(f"\n== {rows[-1]['file']}")
        print(f"   ours {mine['primitives']} prims / {mine['solids']} solids in {mine['seconds']}s"
              f" | theirs {other['entities']} entities in {other['seconds']}s")
        for name, entry in sorted(diff.items(), key=lambda kv: -abs(kv[1]["delta"])):
            if entry["ours"] or entry["theirs"]:
                print(f"   {name:<12} ours {entry['ours']:>6}  theirs {entry['theirs']:>6}  {entry['delta']:+7}")
        if mine["unread"]:
            print(f"   unread by us: {mine['unread']}")
    return rows


if __name__ == "__main__":
    args = sys.argv[1:]
    out = None
    if "--json" in args:
        index = args.index("--json")
        out = args[index + 1]
        args = args[:index] + args[index + 2:]
    rows = main(args)
    if out:
        with open(out, "w") as handle:
            json.dump(rows, handle, indent=1)
        print(f"\nwritten to {out}")
