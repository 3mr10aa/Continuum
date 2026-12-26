"""A synthetic architectural plan at the size of the drawing the gate exists for.

Run it from the repository root:

    python3 ci/drawings/make_synthetic_plan.py ci/drawings/synthetic-plan-187.dxf

The output is checked in, and the manifest pins its sha256, so the gate reads a file whose
content cannot drift under it.

187 wall bodies and 109 door leaves. Not a drawing of his: generated, so it can live in a public
repository. The point is scale - a plan this size has to be read, drawn and photographed by the
same code that reads his - so the CI gate fails if that regresses on size alone.
"""
import sys

T = 200.0
GAP = 900.0

def seg_rect(x0, y0, x1, y1):
    if abs(y1 - y0) <= abs(x1 - x0):
        ya, yb = y0 - T / 2, y0 + T / 2
        return [(x0, ya, x1, ya), (x1, ya, x1, yb), (x1, yb, x0, yb), (x0, yb, x0, ya)]
    xa, xb = x0 - T / 2, x0 + T / 2
    return [(xa, y0, xa, y1), (xa, y1, xb, y1), (xb, y1, xb, y0), (xb, y0, xa, y0)]

def line_with_gaps(a0, a1, fixed, gaps, horizontal):
    spans, start = [], a0
    for c in sorted(gaps):
        spans.append((start, c - GAP / 2))
        start = c + GAP / 2
    spans.append((start, a1))
    walls, leaves = [], []
    for (s, e) in spans:
        if e - s <= 0:
            continue
        walls.append(seg_rect(s, fixed, e, fixed) if horizontal else seg_rect(fixed, s, fixed, e))
    for c in sorted(gaps):
        # The leaf: a door drawn as its own polyline, inside the gap it fills.
        if horizontal:
            leaves.append([(c - GAP / 2, fixed), (c - GAP / 2, fixed + GAP)])
        else:
            leaves.append([(fixed, c - GAP / 2), (fixed + GAP, c - GAP / 2)])
    return walls, leaves

def build(h_lines=39, v_lines=39, length=30000.0, step=3000.0, total_gaps=109):
    walls, leaves = [], []
    gaps_per_line = [0] * (h_lines + v_lines)
    for i in range(total_gaps):
        gaps_per_line[i % len(gaps_per_line)] += 1
    k = 0
    for i in range(h_lines):
        n = gaps_per_line[k]; k += 1
        pos = [(j + 1) * length / (n + 1) for j in range(n)]
        w, l = line_with_gaps(0.0, length, i * step, pos, True)
        walls += w; leaves += l
    for i in range(v_lines):
        n = gaps_per_line[k]; k += 1
        pos = [(j + 1) * length / (n + 1) for j in range(n)]
        w, l = line_with_gaps(0.0, length, i * step, pos, False)
        walls += w; leaves += l
    return walls, leaves

def dxf(walls, leaves, path):
    # A header, because a drawing that states no unit is a drawing the reader has to guess at.
    # This file is generated in millimetres and says so: $INSUNITS 4 is millimetres and
    # $MEASUREMENT 1 is metric. Without it the gate read unit_unknown=true on a fixture we wrote
    # ourselves, and the manifest had to be given a reason for a gap that only existed because
    # the generator never wrote the field. A fixture we write should not need an exemption.
    out = ["0", "SECTION", "2", "HEADER",
           "9", "$ACADVER", "1", "AC1009",
           "9", "$INSUNITS", "70", "4",
           "9", "$MEASUREMENT", "70", "1",
           "0", "ENDSEC",
           "0", "SECTION", "2", "ENTITIES"]
    for rect in walls:
        for (x0, y0, x1, y1) in rect:
            out += ["0", "LINE", "8", "A-WALL", "10", f"{x0:.3f}", "20", f"{y0:.3f}", "30", "0.0",
                    "11", f"{x1:.3f}", "21", f"{y1:.3f}", "31", "0.0"]
    for leaf in leaves:
        out += ["0", "LWPOLYLINE", "8", "A-DOOR", "90", str(len(leaf)), "70", "0"]
        for (x, y) in leaf:
            out += ["10", f"{x:.3f}", "20", f"{y:.3f}"]
    out += ["0", "ENDSEC", "0", "EOF"]
    open(path, "w").write("\n".join(out) + "\n")

if __name__ == "__main__":
    walls, leaves = build()
    dxf(walls, leaves, sys.argv[1] if len(sys.argv) > 1 else "s3.dxf")
    print(f"wall bodies: {len(walls)}  door leaves: {len(leaves)}  lines: {len(walls)*4} polys: {len(leaves)}")
