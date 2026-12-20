"""What the file itself says, before and after our reading, so the shrink is placed not guessed.

Three numbers, twice, from the same DWG in the same run:

  header    $INSUNITS and $MEASUREMENT as the converter wrote them into the DXF
  extents   the bounding box of every LINE, LWPOLYLINE, POLYLINE and INSERT in the converted
            DXF, read here with nothing of ours in the path
  inserts   each INSERT's block name, insertion point and scale

Then the same three after our own reader has run on the same converted file, so a difference
between the two is the reader's doing and not the file's.

Nothing here decides anything: it prints. The verdict belongs to the gate, and the cause belongs
to whoever owns the code the numbers point at.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys


def pairs(path):
    """A DXF as (code, value) pairs. Two lines each, code first, and nothing else is read."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    for index in range(0, len(lines) - 1, 2):
        code = lines[index].strip()
        try:
            yield int(code), lines[index + 1].strip()
        except ValueError:
            continue


def sections(path):
    """The file split into HEADER and ENTITIES, each as its own list of pairs."""
    current = ""
    found = {}
    for code, value in pairs(path):
        if code == 0 and value == "SECTION":
            current = "?"
        elif code == 2 and current == "?":
            current = value
            found.setdefault(current, [])
        elif code == 0 and value == "ENDSEC":
            current = ""
        elif current:
            found[current].append((code, value))
    return found


def header_vars(section):
    values = {}
    name = ""
    for code, value in section:
        if code == 9:
            name = value
        elif code == 70 and name:
            values[name] = value
    return values


def entity_walk(section):
    """Entities with the points that make their box, and the INSERTs with their scale."""
    entities = []
    current = None
    for code, value in section:
        if code == 0:
            if current is not None:
                entities.append(current)
            current = {"type": value, "pts": [], "block": "", "scale": [1.0, 1.0, 1.0],
                       "rotation": 0.0}
            continue
        if current is None:
            continue
        if code == 2:
            current["block"] = value
        elif code in (10, 11):
            current.setdefault("_x", []).append(value)
        elif code in (20, 21):
            current.setdefault("_y", []).append(value)
        elif code == 41:
            current["scale"][0] = _float(value, 1.0)
        elif code == 42:
            current["scale"][1] = _float(value, 1.0)
        elif code == 43:
            current["scale"][2] = _float(value, 1.0)
        elif code == 50:
            current["rotation"] = _float(value, 0.0)
    if current is not None:
        entities.append(current)
    # POLYLINE keeps its vertices in following VERTEX entities; fold them into the polyline so a
    # polyline is one entity with its points, the way the reader counts it.
    folded = []
    for entity in entities:
        if entity["type"] == "VERTEX" and folded and folded[-1]["type"] == "POLYLINE":
            folded[-1]["pts"].extend(_points(entity))
            continue
        if entity["type"] == "SEQEND":
            continue
        entity["pts"] = _points(entity)
        folded.append(entity)
    return folded


def _float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _points(entity):
    xs = entity.pop("_x", [])
    ys = entity.pop("_y", [])
    return [[_float(x, 0.0), _float(y, 0.0)] for x, y in zip(xs, ys)]


def bbox(points):
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def box_line(box):
    if box is None:
        return "(none)"
    return (f"({box[0]:.3f},{box[1]:.3f})..({box[2]:.3f},{box[3]:.3f}) "
            f"size={box[2] - box[0]:.3f}x{box[3] - box[1]:.3f}")


DRAWABLE = {"LINE", "LWPOLYLINE", "POLYLINE", "INSERT"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dwg", required=True)
    parser.add_argument("--converter", required=True, help="dwg2dxf, the one the payload ships")
    parser.add_argument("--payload", default="", help="the app's python folder, for our reader")
    parser.add_argument("--work", required=True)
    args = parser.parse_args()

    with open(args.dwg, "rb") as handle:
        raw = handle.read()
    print(f"dwg measure: file={os.path.basename(args.dwg)} bytes={len(raw)} "
          f"sha256={hashlib.sha256(raw).hexdigest()}")

    os.makedirs(args.work, exist_ok=True)
    dxf = os.path.join(args.work, os.path.splitext(os.path.basename(args.dwg))[0] + ".dxf")
    done = subprocess.run([args.converter, "-y", "-o", dxf, args.dwg],
                          capture_output=True, timeout=600)
    size = os.path.getsize(dxf) if os.path.exists(dxf) else 0
    print(f"dwg measure: converter={args.converter} exit={done.returncode} "
          f"dxf={os.path.basename(dxf)} dxf_bytes={size}")
    if done.returncode != 0 or size == 0:
        tail = (done.stderr or b"").decode("utf-8", "replace")[-400:]
        print(f"dwg measure: the converter produced nothing, so nothing below is measured: {tail}")
        return 1

    found = sections(dxf)
    head = header_vars(found.get("HEADER", []))
    print(f"dwg measure: dxf header $INSUNITS={head.get('$INSUNITS', '(absent)')} "
          f"$MEASUREMENT={head.get('$MEASUREMENT', '(absent)')}")

    entities = entity_walk(found.get("ENTITIES", []))
    counts = {}
    for entity in entities:
        counts[entity["type"]] = counts.get(entity["type"], 0) + 1
    drawable = [e for e in entities if e["type"] in DRAWABLE]
    points = [p for e in drawable for p in e["pts"]]
    print(f"dwg measure: dxf raw entities={len(entities)} "
          f"{' '.join(f'{k}={v}' for k, v in sorted(counts.items()))} "
          f"bbox={box_line(bbox(points))}")
    inserts = [e for e in entities if e["type"] == "INSERT"]
    for entity in inserts[:20]:
        print(f"dwg measure: dxf raw insert block={entity['block'] or '(unnamed)'} "
              f"at={entity['pts'][0] if entity['pts'] else '(none)'} "
              f"scale=({entity['scale'][0]:.4f},{entity['scale'][1]:.4f},{entity['scale'][2]:.4f}) "
              f"rotation={entity['rotation']:.4f}deg")
    if len(inserts) > 20:
        print(f"dwg measure: dxf raw insert: and {len(inserts) - 20} more")

    if not args.payload:
        print("dwg measure: no payload was named, so our reader was not run")
        return 0
    if args.payload not in sys.path:
        sys.path.insert(0, args.payload)
    try:
        from continuum_mcp.programs.autodesk.tools import dxf as reader
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        print(f"dwg measure: our reader could not be imported from {args.payload}: "
              f"{type(error).__name__}: {error}")
        return 1
    read = reader.read_dxf(dxf)
    read_points = []
    for entity in read.get("entities") or []:
        read_points.extend(entity.get("pts") or [])
    for block in (read.get("blocks") or {}).values():
        for entity in (block or []):
            read_points.extend(entity.get("pts") or [])
    stats = read.get("block_stats") or {}
    print(f"dwg measure: reader insunits={read.get('insunits')} "
          f"scale_to_mm={read.get('scale_to_mm')} entities={len(read.get('entities') or [])} "
          f"blocks={len(read.get('blocks') or {})} inserts={stats.get('inserts')} "
          f"expanded={stats.get('expanded')} missing={stats.get('missing')}")
    print(f"dwg measure: reader bbox={box_line(bbox(read_points))} over {len(read_points)} point(s)")
    read_inserts = [e for e in (read.get("entities") or []) if e.get("type") == "INSERT"]
    for entity in read_inserts[:20]:
        print(f"dwg measure: reader insert block={entity.get('name') or '(unnamed)'} "
              f"at={entity.get('pts')} scale=({entity.get('scale')},{entity.get('yscale')}) "
              f"rotation={entity.get('rotation')}")
    if len(read_inserts) > 20:
        print(f"dwg measure: reader insert: and {len(read_inserts) - 20} more")
    return 0


if __name__ == "__main__":
    sys.exit(main())
