"""Offline AutoCAD channel: read/write ASCII DXF with no Autodesk software and no cloud.
Lets plain AutoCAD drawings (DXF, or DWG saved as DXF) enter the loop immediately,
and lets canonical models go back to AutoCAD as editable linework.
Output schema of read_dxf() == AutoLISP extractor output (entities, mm)."""
from __future__ import annotations

import math
import struct
from pathlib import Path

from ....reader.handles import child_handle

INSUNITS_TO_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}


def _pairs(text: str):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        yield lines[i].strip(), lines[i + 1].rstrip("\r")


def unit_scale(pairs) -> dict:
    """The one place that decides what a DXF's units are. Every reader calls this.

    `$INSUNITS` is the file's own declaration and it is the only authority. It is often absent,
    and 0 means "unitless" - and until now both were read as millimetres without a word, which is
    how a drawing authored in metres reached the page with one-unit walls and a number that looked
    as authoritative as a measured one. When the file does not declare its units, this says so and
    names the rule it used: `$MEASUREMENT` decides the system (1 metric, 0 imperial), and a metric
    drawing with no declared unit is read as millimetres, an imperial one as inches. The caller
    passes `declared: false` on to the page and to the run log, so nobody is handed a guess
    dressed as a measurement.
    """
    insunits = None
    measurement = None
    for i, (c, v) in enumerate(pairs):
        if c != "9" or i + 1 >= len(pairs):
            continue
        if v == "$INSUNITS":
            try:
                insunits = int(float(pairs[i + 1][1]))
            except (TypeError, ValueError):
                insunits = None
        elif v == "$MEASUREMENT":
            try:
                measurement = int(float(pairs[i + 1][1]))
            except (TypeError, ValueError):
                measurement = None
    if insunits not in (None, 0) and insunits in INSUNITS_TO_MM:
        return {"insunits": insunits, "measurement": measurement, "declared": True,
                "scale_to_mm": INSUNITS_TO_MM[insunits],
                "rule": f"$INSUNITS {insunits} declares the unit"}
    if measurement == 1:
        return {"insunits": insunits, "measurement": measurement, "declared": False,
                "scale_to_mm": 1.0,
                "rule": "the file declares no unit; $MEASUREMENT 1 (metric) so it is read as millimetres"}
    # Neither declared: the drawing itself decides, from its own point positions - Amr's rule of
    # 8 December is that a file with no declared unit is solved from the drawing's source, not
    # guessed and not left wrong. The decision needs the extent, so it is taken after the parse;
    # this says only that it is pending.
    return {"insunits": insunits, "measurement": measurement, "declared": False,
            "scale_to_mm": 1.0, "pending_extent": True,
            "rule": "the file declares no unit; the drawing's own extent decides"}


# A building's overall size, in metres. Below this a whole drawing is a detail of a fastener;
# above it, a site plan rather than a building. The inference only chooses between the two
# readings of the same numbers - millimetres and metres - and never invents a third.
BUILDING_MIN_M = 1.0
BUILDING_MAX_M = 500.0


def decide_by_extent(extent_units: float, decision: dict) -> dict:
    """The unit of an undeclared drawing, from how big the drawing is.

    The same numbers read two ways: as millimetres the drawing is `extent / 1000` m across, as
    metres it is `extent` m across. Whichever lands inside a plausible building wins, and only
    when exactly one does. Both inside or neither inside keeps millimetres, which is what this
    reader has always done, and every case says which reading it took and the numbers behind it.
    """
    out = dict(decision)
    extent = float(extent_units or 0.0)
    as_mm_m = extent / 1000.0
    as_m_m = extent
    mm_ok = BUILDING_MIN_M <= as_mm_m <= BUILDING_MAX_M
    m_ok = BUILDING_MIN_M <= as_m_m <= BUILDING_MAX_M
    out.update({"extent_units": round(extent, 4), "size_as_millimetres_m": round(as_mm_m, 4),
                "size_as_metres_m": round(as_m_m, 4)})
    if m_ok and not mm_ok:
        out["scale_to_mm"] = 1000.0
        out["rule"] = (f"the file declares no unit; it measures {extent:g} across, which is "
                       f"{as_m_m:g} m read as metres and {as_mm_m:g} m read as millimetres, "
                       f"so it is read as metres")
    else:
        out["scale_to_mm"] = 1.0
        why = ("both readings are a building" if (mm_ok and m_ok)
               else "neither reading is a building" if not (mm_ok or m_ok)
               else "millimetres is the reading in range")
        out["rule"] = (f"the file declares no unit; it measures {extent:g} across, which is "
                       f"{as_mm_m:g} m read as millimetres and {as_m_m:g} m read as metres, "
                       f"so it is read as millimetres ({why})")
    out.pop("pending_extent", None)
    return out
    # $MEASUREMENT 0 is not a promise about the drawing: it is the default in a great many files,
    # and turning it into a 25.4 multiplier would resize a drawing that is simply in millimetres
    # into one that is wrong in a way that looks authoritative. Absent units stay undeclared, are
    # read as millimetres, and say so; the per-element correction is where a mixed drawing is
    # actually handled.
    return {"insunits": insunits, "measurement": measurement, "declared": False,
            "scale_to_mm": 1.0,
            "rule": "the file declares no unit; it is read as millimetres, and this is a rule, not a measurement from the file"}


# The record types this reader hands to the unified reader instead of parsing itself. It used
# to skip them outright: they were absent from the table that decides whether a 0-code starts a
# record at all, so a DIMENSION, a HATCH, a LEADER, a SOLID or a POINT never became a record and
# vanished before any other code saw it - Amr's plan lost 560 dimensions and 186 hatches that
# way. The parsing lives in programs/unified/dxf_reader.py, which reads all five and has tests;
# this reader only collects the record's own pairs and asks it, so there is one parser and not
# two that drift.
ANNOTATION_TYPES = ("DIMENSION", "HATCH", "LEADER", "SOLID", "POINT", "ARC")


def _collect(target: dict, code: str, value: str) -> None:
    """Keep a delegated record's own group codes, in the order the file wrote them."""
    target["_pairs"].append((code, value))


def _from_annotation(entity: dict):
    """A delegated record -> this reader's entity shape, or None when it carries no geometry."""
    from ...unified.dxf_reader import _Record, _primitive

    record = _Record(str(entity.get("type") or ""))
    try:
        record.data = [(int(code), value) for code, value in entity.get("_pairs") or []]
    except (TypeError, ValueError):
        return None
    try:
        got = _primitive(record)
    except Exception:  # noqa: BLE001 - one unreadable record must not fail the drawing
        return None
    if not got:
        return None
    points = [list(p) for p in (got.get("pts") or [])
              if isinstance(p, (list, tuple)) and len(p) >= 2]
    if not points:
        return None
    # An arc comes back from the unified reader as an approximated polyline; the page names it
    # by what the file wrote, so the tally says arcs are read instead of leaving them unread.
    kind = "ARC" if str(entity.get("type") or "").upper() == "ARC" else str(got.get("type") or entity.get("type") or "").upper()
    out = {"type": kind,
           "layer": got.get("layer") or entity.get("layer") or "0", "pts": points}
    # The record's own handle survives the delegation too: an entity built from a record that
    # went through another parser is still the entity the file named, and an anonymous one
    # cannot be followed from the file to the screen.
    if entity.get("handle"):
        out["handle"] = entity["handle"]
    if got.get("closed"):
        out["closed"] = True
    if got.get("text"):
        out["text"] = got["text"]
    if got.get("measurement") is not None:
        out["measurement"] = got["measurement"]
    return out

BINARY_SIG = b"AutoCAD Binary DXF\r\n\x1a\x00"

_STR_CODES = set(range(0, 10)) | set(range(100, 110)) | set(range(300, 310)) \
    | set(range(320, 370)) | set(range(390, 400)) | set(range(410, 420)) \
    | set(range(430, 440)) | set(range(470, 482)) \
    | {999} | set(range(1000, 1010))
_DBL_CODES = set(range(10, 60)) | set(range(110, 150)) | set(range(210, 240)) \
    | set(range(460, 470)) | set(range(1010, 1060))
_INT16_CODES = set(range(60, 80)) | set(range(170, 180)) | set(range(270, 290)) \
    | set(range(370, 390)) | set(range(400, 410)) | {1060, 1070}
_INT32_CODES = set(range(90, 100)) | set(range(420, 430)) | set(range(440, 460)) | {1071}
_INT64_CODES = set(range(160, 170))
_BIN_CODES = set(range(310, 320))


def binary_to_text(raw: bytes) -> str:
    """A binary DXF as the ASCII pairs the rest of this module already reads.

    A binary DXF is the same drawing in a different envelope: a signature, then the same
    group code / value pairs, with the code as one byte (255 escapes a two-byte code) and
    the value typed by its code. Refusing it with "is this an ASCII DXF?" asked the person
    to convert a file the reader can convert itself.
    """
    if not raw.startswith(BINARY_SIG):
        raise ValueError("not a binary DXF")
    i, n, out = len(BINARY_SIG), len(raw), []
    # Two writers put the group code in the envelope differently: AutoCAD writes one byte
    # (255 escapes a two-byte code), while the files this project actually receives carry
    # the code as a two-byte little-endian number. Reading a two-byte file as one-byte
    # produced an empty first pair and then noise, so the width comes from the first
    # record: a code 0 in two bytes is 00 00 followed by the start of "SECTION".
    wide = raw[i + 1:i + 2] == b"\x00" and 32 <= raw[i + 2] < 127
    while i < n:
        if wide:
            if i + 2 > n:
                break
            code = raw[i] | (raw[i + 1] << 8); i += 2
        else:
            code = raw[i]; i += 1
            if code == 255:
                if i + 2 > n:
                    break
                code = int.from_bytes(raw[i:i + 2], "little"); i += 2
        if code in _STR_CODES:
            j = raw.find(b"\x00", i)
            if j < 0:
                break
            value = raw[i:j].decode("utf-8", errors="replace"); i = j + 1
        elif code in _DBL_CODES:
            if i + 8 > n:
                break
            value = repr(struct.unpack("<d", raw[i:i + 8])[0]); i += 8
        elif code in _INT16_CODES:
            if i + 2 > n:
                break
            value = str(struct.unpack("<h", raw[i:i + 2])[0]); i += 2
        elif code in _INT32_CODES:
            if i + 4 > n:
                break
            value = str(struct.unpack("<i", raw[i:i + 4])[0]); i += 4
        elif 290 <= code <= 299:
            if i >= n:
                break
            value = str(raw[i]); i += 1
        elif code in _INT64_CODES:
            if i + 8 > n:
                break
            value = str(struct.unpack("<q", raw[i:i + 8])[0]); i += 8
        elif code in _BIN_CODES:
            # A binary chunk is length-prefixed: one byte of length, then that many bytes.
            if i >= n:
                break
            ln = raw[i]; i += 1
            if i + ln > n:
                break
            value = raw[i:i + ln].hex(); i += ln
        else:
            # A code this reader does not know how to size: stop at the last whole pair
            # rather than slide the cursor by a guess and read noise as geometry.
            break
        out.append(f"{code}\n{value}\n")
    return "".join(out)


def read_dxf(path: str) -> dict:
    raw = Path(path).read_bytes()
    if raw.startswith(BINARY_SIG):
        text = binary_to_text(raw)
    else:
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
            elif v in ANNOTATION_TYPES:
                cur = {"type": v, "layer": "0", "pts": [], "_pairs": []}
            elif v in ("LINE", "LWPOLYLINE", "POLYLINE", "INSERT", "CIRCLE", "TEXT", "MTEXT"):
                cur = {"type": "TEXT" if v == "MTEXT" else v, "layer": "0", "pts": [], "_x": None}
                if v == "LWPOLYLINE":
                    cur["closed"] = False
                if v == "POLYLINE":
                    cur["closed"] = False; poly = cur; cur = None
            i += 1; continue
        tgt = cur if cur is not None else (poly if poly is not None and c in ("5", "8", "70") else None)
        if tgt is not None:
            # Group 5 is the handle: the name the FILE gives this entity, and the only thing
            # that can tie a shape here to the same shape read by another path. Dropping it
            # made every entity anonymous, so no element could be followed from the file to
            # the screen. It is kept exactly as written, not normalised.
            if c == "5":
                tgt["handle"] = v.strip()
            elif "_pairs" in tgt:
                _collect(tgt, c, v)
            else:
                _apply(tgt, c, v)
        i += 1
    if cur is not None:
        ents.append(cur)
    out = []
    for e in ents:
        if "_pairs" in e:
            got = _from_annotation(e)
            if got is not None:
                out.append(got)
            continue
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
    units = unit_scale(pairs)
    if units.get("pending_extent"):
        # The extent of the drawing in its own units, before any scaling: the numbers the unit
        # decision is made from, so the line can print them.
        (mut_x0, mut_y0, mut_x1, mut_y1) = (None, None, None, None)
        for e in out:
            for p in e.get("pts") or []:
                mut_x0 = p[0] if mut_x0 is None else min(mut_x0, p[0])
                mut_y0 = p[1] if mut_y0 is None else min(mut_y0, p[1])
                mut_x1 = p[0] if mut_x1 is None else max(mut_x1, p[0])
                mut_y1 = p[1] if mut_y1 is None else max(mut_y1, p[1])
        extent = 0.0
        if mut_x0 is not None:
            extent = max(mut_x1 - mut_x0, mut_y1 - mut_y0)
        units = decide_by_extent(extent, units)
    s = units["scale_to_mm"]
    for e in out:
        e["pts"] = [[round(p[0] * s, 4), round(p[1] * s, 4)] for p in e["pts"]]
        if "radius" in e:
            e["radius"] *= s
    blocks = read_blocks(pairs)
    for block in blocks.values():
        for e in block["entities"]:
            if e.get("pts"):
                e["pts"] = [[round(p[0] * s, 4), round(p[1] * s, 4)] for p in e["pts"]]
    out, block_stats = explode_inserts(out, blocks)
    return {"insunits": units["insunits"], "scale_to_mm": s, "entities": out,
            "blocks": blocks, "block_stats": block_stats, "units": units}


BLOCK_ENTITIES = ("LINE", "LWPOLYLINE", "POLYLINE", "INSERT", "CIRCLE", "ARC", "TEXT", "MTEXT",
                  "SOLID", "POINT")


def _finish_entity(e: dict) -> dict:
    """The same tidying for an entity wherever it was written: a line's second point, a trailing
    x with no y, the scratch keys the parser uses. Block entities used to skip this, so a wall
    inside a block came out with one point and no end and recognised as nothing."""
    if "_vertex" in e:
        return e
    e.pop("_x", None)
    e.pop("_y2", None)
    if e["type"] == "LINE" and len(e.get("pts") or []) == 1 and "_end" in e:
        e["pts"].append(e.pop("_end"))
    e.pop("_end", None)
    return e


def read_blocks(pairs) -> dict:
    """The BLOCKS section: every definition, with its base point and the entities it holds.

    A drawing keeps most of its geometry in here and places it with an INSERT. The reader below
    used to walk the ENTITIES section and stop, so a wall drawn inside a block did not exist as
    far as the model was concerned: on a real drawing 857 of 1,081 shapes sat in blocks and the
    page drew a rectangle. This is the half that was missing, parsed by the same `_apply` the
    model space uses so an entity reads the same wherever it is written.
    """
    blocks: dict[str, dict] = {}
    section = None
    cur_block = None
    cur = None
    poly = None
    i = 0
    while i < len(pairs):
        c, v = pairs[i]
        if c == "0" and v == "SECTION":
            section = pairs[i + 1][1].strip() if i + 1 < len(pairs) else None
            i += 2
            continue
        if c == "0" and v == "ENDSEC":
            section = None
        if section != "BLOCKS":
            i += 1
            continue
        if c == "0":
            if cur is not None:
                cur_block["entities"].append(cur)
                cur = None
            if v == "BLOCK":
                cur_block = {"name": "", "base": [0.0, 0.0], "entities": []}
            elif v == "ENDBLK":
                if cur_block is not None and cur_block.get("name"):
                    blocks[cur_block["name"]] = cur_block
                cur_block = None
            elif cur_block is not None:
                if v == "VERTEX" and poly is not None:
                    cur = {"_vertex": poly}
                elif v == "SEQEND" and poly is not None:
                    cur_block["entities"].append(poly)
                    poly = None
                elif v in ANNOTATION_TYPES:
                    cur = {"type": v, "layer": "0", "pts": [], "_pairs": []}
                elif v in BLOCK_ENTITIES:
                    cur = {"type": "TEXT" if v == "MTEXT" else v, "layer": "0", "pts": [], "_x": None}
                    if v in ("LWPOLYLINE", "POLYLINE"):
                        cur["closed"] = False
                    if v == "POLYLINE":
                        poly = cur
                        cur = None
            i += 1
            continue
        if cur_block is not None:
            if c == "2" and not cur_block["name"] and cur is None:
                cur_block["name"] = v.strip()
            elif c in ("10", "20") and cur is None and poly is None:
                # The block's own base point, written before any entity.
                if c == "10":
                    cur_block["base"][0] = float(v)
                else:
                    cur_block["base"][1] = float(v)
            else:
                tgt = cur if cur is not None else (poly if poly is not None and c in ("5", "8", "70") else None)
                if tgt is not None:
                    if c == "5":
                        tgt["handle"] = v.strip()
                    if "_pairs" in tgt:
                        _collect(tgt, c, v)
                    else:
                        _apply(tgt, c, v)
        i += 1
    if cur is not None and cur_block is not None:
        cur_block["entities"].append(cur)
    for block in blocks.values():
        finished = []
        for e in block["entities"]:
            if "_pairs" in e:
                got = _from_annotation(e)
                if got is not None:
                    finished.append(got)
                continue
            if "_vertex" not in e and e.get("pts"):
                finished.append(_finish_entity(e))
        block["entities"] = finished
    return blocks


def _placed(point, base, sx, sy, rot, at):
    """One point of a block, in the drawing: scaled about the base, turned, then placed."""
    x = (point[0] - base[0]) * sx
    y = (point[1] - base[1]) * sy
    c, s = math.cos(rot), math.sin(rot)
    return [round(at[0] + x * c - y * s, 6), round(at[1] + x * s + y * c, 6)]


MAX_BLOCK_DEPTH = 8


def explode_inserts(entities, blocks, *, depth=0, stack=()):
    """Every INSERT replaced by the geometry it places, in place, with its transform applied.

    The one implementation: the page's read (`read_dxf`) and the drawing tool's read
    (`dxf_geometry`) both call this, so a block is expanded by the same arithmetic in both and
    a fix here is a fix in both. A block that is missing, or a block that places itself, keeps
    its INSERT and is counted as such rather than silently vanishing.

    The INSERT itself stays in the output: the recogniser reads a door or a window from the
    placement's own name and point, and dropping it would trade one lost reading for another.
    """
    out: list[dict] = []
    # `missing` is a count, and a count of a thing nobody can name is a number a person has to
    # take on trust. The names travel beside it, so the block that is not in the file can be
    # looked for instead of guessed at.
    stats = {"inserts": 0, "expanded": 0, "missing": 0, "too_deep": 0, "geometry": 0,
             "missing_names": [], "too_deep_names": []}
    for e in entities:
        if e.get("type") != "INSERT":
            out.append(e)
            continue
        stats["inserts"] += 1
        name = str(e.get("name") or "")
        block = blocks.get(name)
        if block is None:
            stats["missing"] += 1
            stats["missing_names"].append(name)
            out.append(e)
            continue
        if name in stack or depth >= MAX_BLOCK_DEPTH:
            stats["too_deep"] += 1
            stats["too_deep_names"].append(name)
            out.append(e)
            continue
        at = (e.get("pts") or [[0.0, 0.0]])[0]
        sx = float(e.get("scale") or 1.0)
        sy = float(e.get("yscale") or e.get("scale") or 1.0)
        rot = float(e.get("rotation") or 0.0)
        base = block.get("base") or [0.0, 0.0]
        layer = e.get("layer") or "0"
        inner, sub = explode_inserts(block.get("entities") or [], blocks,
                                     depth=depth + 1, stack=stack + (name,))
        for key in ("inserts", "expanded", "missing", "too_deep", "geometry"):
            stats[key] += sub[key]
        for key in ("missing_names", "too_deep_names"):
            stats[key].extend(sub[key])
        # The placement stays: a door or a window is read from the INSERT's own name and
        # point, so the block's linework is added beside it rather than instead of it.
        out.append(e)
        for child in inner:
            placed = dict(child)
            # The child is named by the block it was placed from, in the one place every
            # name is built: a name that does not say where it lives is a name that cannot
            # be matched to the same element read by another path.
            placed["handle"] = child_handle(e.get("handle"), child.get("handle"))
            placed["pts"] = [_placed(p, base, sx, sy, rot, at) for p in (child.get("pts") or [])]
            if "radius" in child:
                placed["radius"] = float(child["radius"]) * abs(sx)
            # A layer 0 inside a block is drawn on the layer of the placement, as AutoCAD does.
            if str(child.get("layer") or "0") == "0":
                placed["layer"] = layer
            if placed["pts"]:
                placed["from_block"] = name
                out.append(placed)
                stats["geometry"] += 1
        stats["expanded"] += 1
    return out, stats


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
    elif c == "42" and e["type"] == "INSERT":
        e["yscale"] = float(v)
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
