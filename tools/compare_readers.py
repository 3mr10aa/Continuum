"""Our reader's census, in the columns a second reader can be compared against.

elements · lines · texts · dimensions · points · hatch · unknown

"elements" is what the reader made of the file: solids it can build. The rest are what it
read, so a difference against another reader names a type instead of a total. Nothing here
guesses: a type the ledger never saw is 0, and "unknown" is the ledger's unread count, which
must be 0 for a file to count as read.
"""
import json
import sys

sys.path.insert(0, "/workspace/ua/engine")
from continuum_mcp.core_geometry import read_drawing

GEOMETRY = ("line", "poly", "circle", "arc", "ellipse", "spline", "solid", "3dface", "mesh")


def census(path):
    drawing = read_drawing(path)
    model = drawing["model"]
    types = (model.get("ledger") or {}).get("types") or {}
    counts = model.get("counts") or {}

    def total(*names):
        return sum(int((types.get(name) or {}).get("read") or 0) for name in names)

    known = set(GEOMETRY) | {"text", "mtext", "attdef", "point", "dimension", "hatch", "insert"}
    return {
        "file": path.rsplit("/", 1)[-1],
        "elements": counts.get("solids") or counts.get("modelled") or 0,
        "primitives": counts.get("primitives") or 0,
        "lines": total("line", "poly", "circle", "arc", "ellipse", "spline"),
        "texts": total("text", "mtext", "attdef"),
        "dimensions": total("dimension"),
        "points": total("point"),
        "hatch": total("hatch"),
        "inserts": total("insert"),
        "unknown": sum(int((types.get(name) or {}).get("unread") or 0) for name in types)
        + sum(int(entry.get("read") or 0) for name, entry in types.items() if name not in known),
        "types": {name: int(entry.get("read") or 0) for name, entry in sorted(types.items())},
        "dropped": counts.get("dropped"),
    }


if __name__ == "__main__":
    rows = [census(path) for path in sys.argv[1:]]
    print(json.dumps(rows, indent=1))
    head = ("file", "elements", "primitives", "lines", "texts", "dimensions", "points", "hatch", "unknown")
    print(" | ".join(head))
    for row in rows:
        print(" | ".join(str(row[key]) for key in head))
