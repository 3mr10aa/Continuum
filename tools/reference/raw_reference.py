"""Raw DXF reference v2: group-code parse + block expansion, no reader code, no ezdxf.

Output: per-layer segments in millimetres, plus counts. A block insert is expanded by applying
its own rotation/scale/translation to the block's entities - arithmetic any CAD does, not an
interpretation of what the geometry means.
"""
import json
import math
import os
import sys
from collections import defaultdict

UNITS_MM = {0: None, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}


def parse(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    n = len(lines)
    section = None
    expect_name = False
    insunits = None
    hdr_var = None

    blocks = defaultdict(list)      # name -> [entity dict]
    entities = []
    counts = defaultdict(int)

    cur = None                      # entity being read
    layer = ""
    c = defaultdict(list)
    flags = {}
    poly = None
    block_name = None
    mode = None                     # "ENTITIES" | "BLOCK"

    def flush():
        nonlocal cur, layer, c, flags
        if cur is None:
            return
        rec = {"t": cur, "layer": layer, "c": dict(c), "flags": dict(flags)}
        if mode == "BLOCK" and block_name is not None:
            blocks[block_name].append(rec)
        elif mode == "ENTITIES":
            entities.append(rec)
            counts[cur] += 1
        cur, layer, c, flags = None, "", defaultdict(list), {}

    def close_poly():
        nonlocal poly
        if not poly:
            return
        rec = {"t": "POLYLINE", "layer": poly["layer"],
               "c": {10: [p[0] for p in poly["pts"]], 20: [p[1] for p in poly["pts"]]},
               "flags": {70: 1 if poly["closed"] else 0}}
        if mode == "BLOCK" and block_name is not None:
            blocks[block_name].append(rec)
        elif mode == "ENTITIES":
            entities.append(rec)
            counts["POLYLINE"] += 1
        poly = None

    i = 0
    while i + 1 < n:
        rc, rv = lines[i].strip(), lines[i + 1].rstrip("\r")
        i += 2
        try:
            code = int(rc)
        except ValueError:
            continue
        val = rv.strip()

        if expect_name and code == 2:
            section = val
            mode = "ENTITIES" if val == "ENTITIES" else ("BLOCK" if val == "BLOCKS" else None)
            expect_name = False
            continue
        if code == 9 and section == "HEADER":
            hdr_var = val
            continue
        if hdr_var == "$INSUNITS" and code == 70:
            try:
                insunits = int(val)
            except ValueError:
                insunits = None
            hdr_var = None
            continue
        if code == 0:
            v = val
            if v == "SECTION":
                flush(); close_poly(); expect_name = True; continue
            if v == "ENDSEC":
                flush(); close_poly(); section = None; mode = None; continue
            if section == "BLOCKS":
                if v == "BLOCK":
                    flush(); close_poly(); mode = "BLOCK"; block_name = None; continue
                if v == "ENDBLK":
                    flush(); close_poly(); mode = None; block_name = None; continue
                if v == "VERTEX" and poly is not None:
                    cur = "VERTEX"; c = defaultdict(list); continue
                flush()
                if v == "POLYLINE":
                    close_poly(); poly = {"layer": "", "pts": [], "closed": False}
                    cur = "POLYLINE-PENDING"; continue
                close_poly(); cur = v; continue
            if section != "ENTITIES":
                continue
            if v == "VERTEX" and poly is not None:
                cur = "VERTEX"; c = defaultdict(list); continue
            flush()
            if v == "POLYLINE":
                close_poly(); poly = {"layer": "", "pts": [], "closed": False}
                cur = "POLYLINE-PENDING"; continue
            close_poly(); cur = v; continue

        if cur == "VERTEX":
            if code == 10:
                c[10].append(float(val) if val else 0.0)
            elif code == 20:
                if c[10]:
                    poly["pts"].append((c[10].pop(), float(val) if val else 0.0))
            continue
        if cur == "POLYLINE-PENDING":
            if code == 8:
                poly["layer"] = val
            elif code == 70:
                try:
                    poly["closed"] = bool(int(val) & 1)
                except ValueError:
                    pass
            elif code == 2 and mode == "BLOCK":
                block_name = val
            continue

        if cur is None:
            if code == 2 and mode == "BLOCK":
                block_name = val
            continue
        if code == 2:
            c[2].append(val)
        elif code == 8:
            layer = val
        elif code == 70:
            try:
                flags[70] = int(val)
            except ValueError:
                pass
        elif code in (10, 11, 20, 21, 40, 41, 42, 50, 51, 12, 22):
            try:
                c[code].append(float(val))
            except ValueError:
                pass

    flush(); close_poly()
    return insunits, entities, blocks, counts


def transform(x, y, ins, rot, sx, sy):
    ca, sa = math.cos(rot), math.sin(rot)
    X, Y = x * sx, y * sy
    return (ins[0] + X * ca - Y * sa, ins[1] + X * sa + Y * ca)


def segments(entities, blocks, scale, depth=0, out=None, limit=8):
    """Every drawable primitive as 2-D segments in mm, with its layer."""
    if out is None:
        out = []
    for e in entities:
        t, L, c = e["t"], e["layer"], e["c"]
        try:
            if t == "LINE":
                a = (c[10][0] * scale, c[20][0] * scale)
                b = (c[11][0] * scale, c[21][0] * scale)
                out.append((L, a[0], a[1], b[0], b[1]))
            elif t == "LWPOLYLINE":
                p = [(x * scale, y * scale) for x, y in zip(c[10], c[20])]
                for a, b in zip(p, p[1:]):
                    out.append((L, a[0], a[1], b[0], b[1]))
                if (e["flags"].get(70, 0) & 1) and len(p) > 2:
                    out.append((L, p[-1][0], p[-1][1], p[0][0], p[0][1]))
            elif t == "POLYLINE":
                p = [(x * scale, y * scale) for x, y in zip(c[10], c[20])]
                for a, b in zip(p, p[1:]):
                    out.append((L, a[0], a[1], b[0], b[1]))
                if (e["flags"].get(70, 0) & 1) and len(p) > 2:
                    out.append((L, p[-1][0], p[-1][1], p[0][0], p[0][1]))
            elif t in ("ARC", "CIRCLE"):
                ctr = (c[10][0] * scale, c[20][0] * scale)
                r = c[40][0] * scale
                if t == "CIRCLE":
                    lo, hi = 0.0, 2 * math.pi
                else:
                    lo, hi = math.radians(c[50][0]), math.radians(c[51][0])
                    if hi <= lo:
                        hi += 2 * math.pi
                steps = max(4, int((hi - lo) / (math.pi / 16)))
                prev = None
                for k in range(steps + 1):
                    ang = lo + (hi - lo) * k / steps
                    p = (ctr[0] + r * math.cos(ang), ctr[1] + r * math.sin(ang))
                    if prev is not None:
                        out.append((L, prev[0], prev[1], p[0], p[1]))
                    prev = p
            elif t == "INSERT" and depth < limit:
                name = (c[2] or [""])[0]
                ins = (c[10][0] * scale, c[20][0] * scale)
                sx = c[41][0] if c.get(41) else 1.0
                sy = c[42][0] if c.get(42) else 1.0
                rot = math.radians(c[50][0]) if c.get(50) else 0.0
                kids = blocks.get(name) or []
                moved = []
                for k in kids:
                    kc = {key: list(v) for key, v in k["c"].items()}
                    for key in (10, 11, 12):
                        if kc.get(key):
                            xs = kc[key]
                            ys = kc.get(key + 10) or []
                            newx, newy = [], []
                            for j, x in enumerate(xs):
                                y = ys[j] if j < len(ys) else 0.0
                                tx, ty = transform(x, y, (ins[0] / scale, ins[1] / scale), rot, sx, sy)
                                newx.append(tx)
                                newy.append(ty)
                            kc[key] = newx
                            kc[key + 10] = newy
                    moved.append({"t": k["t"], "layer": k["layer"], "c": kc, "flags": k["flags"]})
                segments(moved, blocks, scale, depth + 1, out, limit)
        except (KeyError, IndexError, TypeError):
            continue
    return out


def header_facts(path):
    """The facts the unit is decided from, read as pairs: the header's own numbers."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    out = {"insunits": None, "measurement": None, "extmin": None, "extmax": None,
           "dimension_values": []}
    name = None
    i, n = 0, len(lines)
    cur = None
    while i + 1 < n:
        c, v = lines[i].strip(), lines[i + 1].strip()
        i += 2
        if c == "0" and v == "ENDSEC" and name is not None and out["extmax"] is not None:
            break
        if c == "9":
            name = v
            continue
        if name == "$INSUNITS" and c == "70":
            out["insunits"] = int(v)
        elif name == "$MEASUREMENT" and c == "70":
            out["measurement"] = int(v)
        elif name in ("$EXTMIN", "$EXTMAX") and c in ("10", "20"):
            key = "extmin" if name == "$EXTMIN" else "extmax"
            out.setdefault(key + "_xy", {})[c] = float(v)
        if c == "0":
            if cur == "DIMENSION" and cur_42 is not None:
                out["dimension_values"].append(round(cur_42, 4))
            cur = v
            cur_42 = None
        elif cur == "DIMENSION" and c == "42":
            try:
                cur_42 = float(v)
            except ValueError:
                pass
    for key in ("extmin", "extmax"):
        xy = out.pop(key + "_xy", None)
        if xy:
            out[key] = [xy.get("10"), xy.get("20")]
    return out


def main(path, unit_mm=None):
    insunits, entities, blocks, counts = parse(path)
    facts = header_facts(path)
    unit = UNITS_MM.get(insunits) if insunits in UNITS_MM else None
    if unit_mm is not None:
        unit = float(unit_mm)
    scale = unit if unit else 1.0
    segs = segments(entities, blocks, scale)
    per_layer = defaultdict(lambda: {"segments": 0, "length_mm": 0.0})
    pts = defaultdict(list)
    for L, x1, y1, x2, y2 in segs:
        d = math.dist((x1, y1), (x2, y2))
        per_layer[L]["segments"] += 1
        per_layer[L]["length_mm"] += d
        pts[L] += [(x1, y1), (x2, y2)]
    for L in per_layer:
        p = pts[L]
        per_layer[L]["bbox_mm"] = [round(min(x for x, y in p), 1), round(min(y for x, y in p), 1),
                                   round(max(x for x, y in p), 1), round(max(y for x, y in p), 1)]
        per_layer[L]["length_mm"] = round(per_layer[L]["length_mm"], 1)
    out = {
        "file": path,
        "insunits": insunits,
        "unit_mm": unit,
        "unit_from": "declared" if unit_mm is None else "given",
        "header": facts,
        "entities_unexpanded": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "blocks_defined": len(blocks),
        "segments_total": len(segs),
        "length_total_mm": round(sum(v["length_mm"] for v in per_layer.values()), 1),
        "per_layer": {k: dict(v) for k, v in sorted(per_layer.items(), key=lambda kv: -kv[1]["length_mm"])},
    }
    segments_path = os.environ.get("RAW_REFERENCE_SEGMENTS")
    if segments_path:
        with open(segments_path, "w") as fh:
            json.dump({"segments": segs}, fh)
    return out


if __name__ == "__main__":
    given = float(sys.argv[2]) if len(sys.argv) > 2 else None
    print(json.dumps(main(sys.argv[1], given), ensure_ascii=False))
