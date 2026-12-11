"""Offline AutoCAD channel: read/write ASCII DXF with no Autodesk software and no cloud.
Lets plain AutoCAD drawings (DXF, or DWG saved as DXF) enter the loop immediately,
and lets canonical models go back to AutoCAD as editable linework.
Output schema of read_dxf() == AutoLISP extractor output (entities, mm)."""
from __future__ import annotations

import math
from pathlib import Path

INSUNITS_TO_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}


def _pairs(text: str):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        yield lines[i].strip(), lines[i + 1].rstrip("\r")


def read_dxf(path: str) -> dict:
    raw = Path(path).read_bytes()
    text = raw.decode("utf-8", errors="replace") if b"\xef\xbb\xbf" in raw[:3] or _is_utf8(raw) \
        else raw.decode("cp1256", errors="replace")  # older Arabic DXFs
    pairs = list(_pairs(text))
    insunits, section, ents, cur, i = 0, None, [], None, 0
    poly = None
    while i < len(pairs):
        c, v = pairs[i]
        if c == "9" and v == "$INSUNITS" and i + 1 < len(pairs):
            insunits = int(pairs[i + 1][1].strip()); i += 2; continue
        if c == "0" and v == "SECTION":
            section = pairs[i + 1][1].strip() if i + 1 < len(pairs) else None
            i += 2; continue
        if c == "0" and v == "ENDSEC":
            section = None
        if section != "ENTITIES":
            i += 1; continue
        if c == "0":
            if cur is not None:
                ents.append(cur); cur = None
            if v == "VERTEX" and poly is not None:
                cur = {"_vertex": poly}
            elif v == "SEQEND" and poly is not None:
                ents.append(poly); poly = None
            elif v in ("LINE", "LWPOLYLINE", "POLYLINE", "INSERT", "CIRCLE", "TEXT", "MTEXT"):
                cur = {"type": "TEXT" if v == "MTEXT" else v, "layer": "0", "pts": [], "_x": None}
                if v == "LWPOLYLINE":
                    cur["closed"] = False
                if v == "POLYLINE":
                    cur["closed"] = False; poly = cur; cur = None
            i += 1; continue
        tgt = cur if cur is not None else (poly if poly is not None and c in ("8", "70") else None)
        if tgt is not None:
            _apply(tgt, c, v)
        i += 1
    if cur is not None:
        ents.append(cur)
    out = []
    for e in ents:
        if "_vertex" in e:
            if e.get("_x") is not None:  # trailing x without y
                pass
            continue
        e.pop("_x", None); e.pop("_y2", None)
        if e["type"] == "LINE" and len(e["pts"]) == 1 and "_end" in e:
            e["pts"].append(e.pop("_end"))
        e.pop("_end", None)
        if e["pts"]:
            out.append(e)
    s = INSUNITS_TO_MM.get(insunits, 1.0)
    for e in out:
        e["pts"] = [[round(p[0] * s, 4), round(p[1] * s, 4)] for p in e["pts"]]
        if "radius" in e:
            e["radius"] *= s
    return {"insunits": insunits, "scale_to_mm": s, "entities": out}


def _apply(e, c, v):
    if "_vertex" in e:
        poly = e["_vertex"]
        if c == "10":
            e["_vx"] = float(v)
        elif c == "20" and "_vx" in e:
            poly["pts"].append([e.pop("_vx"), float(v)])
        return
    if c == "8":
        e["layer"] = v.strip()
    elif c == "2" and e["type"] == "INSERT":
        e["name"] = v.strip()
    elif c == "1" and e["type"] == "TEXT":
        e["text"] = e.get("text", "") + v
    elif c == "3" and e["type"] == "TEXT":
        e["text"] = e.get("text", "") + v
    elif c == "70" and e["type"] in ("LWPOLYLINE", "POLYLINE"):
        e["closed"] = bool(int(v.strip()) & 1)
    elif c == "40" and e["type"] == "CIRCLE":
        e["radius"] = float(v)
    elif c == "41" and e["type"] == "INSERT":
        e["scale"] = float(v)
    elif c == "50" and e["type"] == "INSERT":
        e["rotation"] = math.radians(float(v))
    elif c == "10":
        e["_x"] = float(v)
    elif c == "20" and e.get("_x") is not None:
        e["pts"].append([e["_x"], float(v)]); e["_x"] = None
    elif c == "11" and e["type"] == "LINE":
        e["_x2"] = float(v)
    elif c == "21" and e["type"] == "LINE":
        e["_end"] = [e.pop("_x2"), float(v)]


def _is_utf8(b: bytes) -> bool:
    try:
        b.decode("utf-8"); return True
    except UnicodeDecodeError:
        return False


# ------------------------------------------------------------------ writer (DXF R12)
def write_dxf(model: dict, path: str) -> dict:
    """Canonical model -> DXF R12 that AutoCAD (any version) opens. Walls as two parallel
    LINEs on A-WALL, openings as INSERTs of DOOR/WINDOW blocks, columns as closed polylines."""
    o = []
    w = lambda c, v: o.extend([str(c), str(v)])
    w(0, "SECTION"); w(2, "HEADER"); w(9, "$ACADVER"); w(1, "AC1009"); w(0, "ENDSEC")
    w(0, "SECTION"); w(2, "TABLES"); w(0, "TABLE"); w(2, "LAYER"); w(70, 4)
    for name, col in (("A-WALL", 7), ("A-DOOR", 3), ("A-GLAZ", 4), ("S-COLS", 1)):
        w(0, "LAYER"); w(2, name); w(70, 0); w(62, col); w(6, "CONTINUOUS")
    w(0, "ENDTAB"); w(0, "ENDSEC")
    w(0, "SECTION"); w(2, "BLOCKS")
    for blk in ("DOOR", "WINDOW"):
        w(0, "BLOCK"); w(8, "0"); w(2, blk); w(70, 0); w(10, 0); w(20, 0); w(30, 0); w(3, blk)
        w(0, "LINE"); w(8, "0"); w(10, -450); w(20, 0); w(30, 0); w(11, 450); w(21, 0); w(31, 0)
        w(0, "ENDBLK"); w(8, "0")
    w(0, "ENDSEC")
    w(0, "SECTION"); w(2, "ENTITIES")
    walls = {x["id"]: x for x in model.get("walls", [])}
    for x in walls.values():
        (ax, ay), (bx, by), t = x["start"], x["end"], x["thickness"]
        L = math.hypot(bx - ax, by - ay) or 1
        nx, ny = -(by - ay) / L * t / 2, (bx - ax) / L * t / 2
        for sgn in (1, -1):
            w(0, "LINE"); w(8, "A-WALL")
            w(10, ax + sgn * nx); w(20, ay + sgn * ny); w(30, 0)
            w(11, bx + sgn * nx); w(21, by + sgn * ny); w(31, 0)
    for op in model.get("openings", []):
        h = walls.get(op.get("host"))
        if not h:
            continue
        (ax, ay), (bx, by) = h["start"], h["end"]
        L = math.hypot(bx - ax, by - ay) or 1
        px, py = ax + (bx - ax) / L * op["offset"], ay + (by - ay) / L * op["offset"]
        door = op["kind"] == "door"
        w(0, "INSERT"); w(8, "A-DOOR" if door else "A-GLAZ"); w(2, "DOOR" if door else "WINDOW")
        w(10, px); w(20, py); w(30, 0); w(41, op["width"] / 900); w(42, 1); w(43, 1)
        w(50, math.degrees(math.atan2(by - ay, bx - ax)))
    for c in model.get("columns", []):
        cx, cy, hw, hd = c["center"][0], c["center"][1], c["width"] / 2, c["depth"] / 2
        w(0, "POLYLINE"); w(8, "S-COLS"); w(66, 1); w(70, 1)
        for vx, vy in ((cx - hw, cy - hd), (cx + hw, cy - hd), (cx + hw, cy + hd), (cx - hw, cy + hd)):
            w(0, "VERTEX"); w(8, "S-COLS"); w(10, vx); w(20, vy); w(30, 0)
        w(0, "SEQEND"); w(8, "S-COLS")
    w(0, "ENDSEC"); w(0, "EOF")
    Path(path).write_text("\n".join(o) + "\n", encoding="utf-8", newline="\r\n")
    return {"saved": path, "walls": len(walls), "openings": len(model.get("openings", [])),
            "columns": len(model.get("columns", []))}
