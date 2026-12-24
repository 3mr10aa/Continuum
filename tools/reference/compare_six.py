"""Six columns: our interpretation against the raw reference, per wall and per file."""
import json
import math
import sys
from collections import defaultdict

TOL_MM = 50.0   # declared, not fitted


def load_segments(path):
    with open(path) as fh:
        return json.load(fh)["segments"]


def point_seg_dist(p, s):
    _, x1, y1, x2, y2 = s
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.dist(p, (x1, y1))
    t = ((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.dist(p, (x1 + t * dx, y1 + t * dy))


def main(measure, segs_path, extent=None):
    """extent: the region to compare in, given independently of our walls.

    It is (minx, miny, maxx, maxy) in millimetres and must come from the file - the header's
    EXTMIN/EXTMAX - not from our walls. A region taken from our walls would cut the reference
    at our own boundary and inflate the coverage, because nothing we did not already cover
    would be counted.
    """
    d = json.load(open(measure))
    walls = d["walls"]
    layers = {w.get("layer") for w in walls}
    segs = [s for s in load_segments(segs_path) if s[0] in layers]

    if extent is not None:
        box = tuple(float(v) for v in extent)
        box_from = "header EXTMIN/EXTMAX"
    else:
        xs = [p[0] for w in walls for p in (w["start"], w["end"])]
        ys = [p[1] for w in walls for p in (w["start"], w["end"])]
        box = (min(xs) - 2000, min(ys) - 2000, max(xs) + 2000, max(ys) + 2000)
        box_from = "our walls +/- 2000 mm (NOT independent)"
    inside = [s for s in segs
              if box[0] <= s[1] <= box[2] and box[1] <= s[2] <= box[3]
              and box[0] <= s[3] <= box[2] and box[1] <= s[4] <= box[3]]

    # A stale header clips real walls: the region comes from the file, so a wall outside it is
    # named rather than dropped. Without this counter the coverage would fall and say nothing.
    outside = []
    if extent is not None:
        for w in walls:
            for p in (tuple(w["start"]), tuple(w["end"])):
                if not (box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]):
                    outside.append({"id": w["id"], "layer": w.get("layer"),
                                    "start": [round(v, 1) for v in w["start"]],
                                    "end": [round(v, 1) for v in w["end"]]})
                    break

    rows = []
    for w in walls:
        a, b = tuple(w["start"]), tuple(w["end"])
        L = math.dist(a, b)
        steps = max(2, int(L / 200.0))
        samples = [(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)
                   for k in range(steps + 1)]
        same = [s for s in inside if s[0] == w.get("layer")]
        if not same:
            rows.append({"id": w["id"], "layer": w.get("layer"), "length_mm": round(L, 1),
                         "hausdorff_mm": None, "why": "no reference line on this layer"})
            continue
        far = max(min(point_seg_dist(p, s) for s in same) for p in samples)
        # the faces are what the file draws: the axis sits half a thickness inside them
        face_pts = []
        for key in ("face_left", "face_right"):
            f = w.get(key) or []
            if len(f) >= 2:
                fa, fb = tuple(f[0]), tuple(f[-1])
                n = max(2, int(math.dist(fa, fb) / 200.0))
                face_pts += [(fa[0] + (fb[0] - fa[0]) * k / n, fa[1] + (fb[1] - fa[1]) * k / n)
                             for k in range(n + 1)]
        face_far = max((min(point_seg_dist(p, s) for s in same) for p in face_pts), default=None)
        rows.append({"id": w["id"], "layer": w.get("layer"), "length_mm": round(L, 1),
                     "hausdorff_mm": round(far, 1),
                     "hausdorff_faces_mm": round(face_far, 1) if face_far is not None else None,
                     "certainty": w.get("certainty")})

    have = [r for r in rows if r["hausdorff_mm"] is not None]
    hs = sorted(r["hausdorff_mm"] for r in have)
    fh = sorted(r["hausdorff_faces_mm"] for r in rows if r.get("hausdorff_faces_mm") is not None)
    our_len = sum(r["length_mm"] for r in rows)
    ref_len = sum(math.dist((s[1], s[2]), (s[3], s[4])) for s in inside)

    # coverage: how much of the reference linework on these layers sits within TOL of a wall axis
    def near_axis(s):
        p = ((s[1] + s[3]) / 2, (s[2] + s[4]) / 2)
        for w in walls:
            a, b = tuple(w["start"]), tuple(w["end"])
            dx, dy = b[0] - a[0], b[1] - a[1]
            dd = dx * dx + dy * dy
            if dd == 0:
                continue
            t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / dd))
            if math.dist(p, (a[0] + t * dx, a[1] + t * dy)) <= (w.get("thickness") or 0) / 2 + TOL_MM:
                return True
        return False

    covered = sum(math.dist((s[1], s[2]), (s[3], s[4])) for s in inside if near_axis(s))

    out = {
        "file": measure,
        "segments_file": segs_path,
        "walls": len(walls),
        "layers": sorted(layers),
        "tolerance_mm": TOL_MM,
        "region_mm": [round(v, 1) for v in box],
        "region_from": box_from,
        "our_axis_length_mm": round(our_len, 1),
        "reference_length_mm": round(ref_len, 1),
        "length_delta_pct": round((our_len - ref_len) / ref_len * 100, 2) if ref_len else None,
        "hausdorff_mm": {"min": hs[0], "median": hs[len(hs) // 2], "p90": hs[int(len(hs) * 0.9)],
                         "max": hs[-1], "walls_measured": len(hs), "walls_unmeasured": len(rows) - len(hs)},
        "reference_covered_by_our_walls_pct": round(covered / ref_len * 100, 2) if ref_len else None,
        "hausdorff_faces_mm": {"min": fh[0], "median": fh[len(fh) // 2], "p90": fh[int(len(fh) * 0.9)],
                               "max": fh[-1], "walls_measured": len(fh)} if fh else None,
        "walls_outside_header_extent": {
            "count": len(outside),
            "walls": outside[:20],
            "note": ("a wall outside the file's own EXTMIN/EXTMAX means the header is older than "
                     "the geometry; the region then clips it, so it is counted and named here"),
        } if extent is not None else {"count": None, "note": "no independent extent was given"},
        "worst": sorted(have, key=lambda r: -r["hausdorff_mm"])[:5],
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    extent = None
    if len(sys.argv) > 3:
        extent = [float(v) for v in sys.argv[3].split(",")]
    main(sys.argv[1], sys.argv[2], extent)
