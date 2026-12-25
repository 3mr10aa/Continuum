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
import math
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
            current = {"type": value, "pts": [], "block": "", "layer": "",
                       "scale": [1.0, 1.0, 1.0], "rotation": 0.0}
            continue
        if current is None:
            continue
        if code == 8:
            current["layer"] = value
        elif code == 2:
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


def blocks_of(section):
    """Each block definition's own box, so an INSERT can be asked how big its contents are."""
    blocks = {}
    current = None
    name = ""
    for code, value in section:
        if code == 0 and value == "BLOCK":
            current = []
        elif code == 0 and value == "ENDBLK":
            if current is not None and name:
                points = [p for entity in entity_walk(current) for p in entity["pts"]]
                blocks[name] = bbox(points)
            current = None
            name = ""
        elif current is not None and code == 2 and not name:
            name = value
        elif current is not None:
            current.append((code, value))
    return blocks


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


def size_of(box):
    if box is None:
        return 0.0
    return ((box[2] - box[0]) ** 2 + (box[3] - box[1]) ** 2) ** 0.5


def median(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def distribution(values):
    """Median, the tenth and ninetieth percentile, and the widest gap - a mixed drawing shows as
    two clusters with a gap between them, not as one average that describes neither."""
    if not values:
        return "none"
    ordered = sorted(values)
    low = ordered[int(0.10 * (len(ordered) - 1))]
    high = ordered[int(0.90 * (len(ordered) - 1))]
    gap_ratio, gap_at = 1.0, 0.0
    for before, after in zip(ordered, ordered[1:]):
        if before > 0 and after / before > gap_ratio:
            gap_ratio, gap_at = after / before, before
    return (f"n={len(ordered)} min={ordered[0]:.3f} p10={low:.3f} median={median(ordered):.3f} "
            f"p90={high:.3f} max={ordered[-1]:.3f} widest_gap={gap_ratio:.1f}x above {gap_at:.3f}")


def split_clusters(values):
    """Two clusters when one gap is far wider than every other, otherwise one."""
    if len(values) < 4:
        return [sorted(values)], 1.0
    ordered = sorted(values)
    best_ratio, best_at = 1.0, 0
    for index in range(len(ordered) - 1):
        before, after = ordered[index], ordered[index + 1]
        if before <= 0:
            continue
        ratio = after / before
        if ratio > best_ratio:
            best_ratio, best_at = ratio, index
    if best_ratio < 10.0:
        return [ordered], best_ratio
    return [ordered[:best_at + 1], ordered[best_at + 1:]], best_ratio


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
    blocks = blocks_of(found.get("BLOCKS", []))
    for name, box in blocks.items():
        print(f"dwg measure: dxf block {name or '(unnamed)'} bbox={box_line(box)} "
              f"diagonal={size_of(box):.3f}")

    def insert_size(entity):
        """How big the INSERT's own contents are, once its scale is applied."""
        box = blocks.get(entity["block"])
        return size_of(box) * max(abs(entity["scale"][0]), abs(entity["scale"][1]))

    inserts = [e for e in entities if e["type"] == "INSERT"]
    for entity in inserts[:20]:
        print(f"dwg measure: dxf raw insert block={entity['block'] or '(unnamed)'} "
              f"at={entity['pts'][0] if entity['pts'] else '(none)'} "
              f"scale=({entity['scale'][0]:.4f},{entity['scale'][1]:.4f},{entity['scale'][2]:.4f}) "
              f"rotation={entity['rotation']:.4f}deg contents_size={insert_size(entity):.3f}")
    if len(inserts) > 20:
        print(f"dwg measure: dxf raw insert: and {len(inserts) - 20} more")

    # Every element's own size, in drawing units: a line's length, a polyline's own box, an
    # INSERT's contents after its scale. A drawing that mixes metres and millimetres shows as two
    # clusters with a wide gap, and an average across both describes neither of them.
    sizes = []
    for entity in drawable:
        sizes.append(insert_size(entity) if entity["type"] == "INSERT"
                     else size_of(bbox(entity["pts"])))
    print(f"dwg measure: sizes (drawing units): {distribution(sizes)}")

    # The longest runs the file actually draws: a LINE's own length, a POLYLINE's path length.
    # If the reader reports walls of 1 unit while the file holds runs hundreds of units long,
    # then the wall detection is picking up short segments, and that is a second defect that
    # does not go away when the units are fixed.
    runs = []
    for entity in drawable:
        if entity["type"] == "INSERT":
            continue
        points = entity["pts"]
        if len(points) > 1:
            length = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
                         for a, b in zip(points, points[1:]))
        else:
            length = 0.0
        runs.append((length, entity["type"], entity.get("layer", ""), len(points)))
    runs.sort(reverse=True)
    for length, kind, layer, count in runs[:4]:
        print(f"dwg measure: longest run {kind} layer={layer or '(none)'} points={count} "
              f"length={length:.3f} units")
    if not runs:
        print("dwg measure: longest run: none, the file draws no lines or polylines")
    clusters, gap = split_clusters(sizes)
    if len(clusters) == 1:
        print(f"dwg measure: sizes: one cluster (widest gap between neighbours {gap:.1f}x)")
    else:
        small, large = clusters[0], clusters[1]
        print(f"dwg measure: sizes: two clusters - {len(small)} small (median "
              f"{median(small):.3f}) and {len(large)} large (median {median(large):.3f}), "
              f"separated by {gap:.1f}x")
        # Two candidate corrections, both printed with their result. Neither is chosen here: the
        # one that collapses the two clusters into one is the one the numbers support.
        for label, factor in (("A: multiply the small cluster by 1000", 1000.0),
                              ("B: divide the small cluster by 1000", 0.001)):
            merged = [v * factor for v in small] + list(large)
            spread = (max(merged) / min(merged)) if merged and min(merged) > 0 else 0.0
            print(f"dwg measure: sizes under {label}: median={median(merged):.3f} "
                  f"min={min(merged):.3f} max={max(merged):.3f} spread={spread:.1f}x")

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
    # Which copy of the engine this measurement imported, named in the log. A proof that reads one
    # build of the reader while the app runs another proves nothing about the app, and on 20
    # December a missing line looked for a while like a dropped field when it was a build that did
    # not have the code yet. Two numbers - where the module came from and what it says it is - make
    # that checkable from the log instead of argued about.
    module_file = getattr(reader, "__file__", "unknown")
    try:
        import continuum_mcp as _pkg
        module_version = getattr(_pkg, "__version__", "unknown")
    except Exception:  # noqa: BLE001 - the absence is the answer
        module_version = "unknown"
    print(f"dwg measure: reader module={module_file} continuum_mcp version={module_version} "
          f"payload={args.payload}")

    read = reader.read_dxf(dxf)

    def points_of(items):
        """Whatever shape the reader returns, take the points that are really there.

        The first run of this died on "str object has no attribute get" because a block is not
        always a list of entity dicts, and a measurement that crashes on a shape it did not expect
        reports nothing at all.
        """
        found = []
        for entity in items or []:
            if isinstance(entity, dict):
                found.extend(p for p in (entity.get("pts") or []) if isinstance(p, (list, tuple)))
            elif isinstance(entity, (list, tuple)) and len(entity) == 2:
                found.append(entity)
        return found

    read_points = points_of(read.get("entities"))
    for block in (read.get("blocks") or {}).values():
        if isinstance(block, dict):
            read_points.extend(points_of(block.get("entities")))
        else:
            read_points.extend(points_of(block))
    stats = read.get("block_stats") or {}
    print(f"dwg measure: reader insunits={read.get('insunits')} "
          f"scale_to_mm={read.get('scale_to_mm')} entities={len(read.get('entities') or [])} "
          f"blocks={len(read.get('blocks') or {})} inserts={stats.get('inserts')} "
          f"expanded={stats.get('expanded')} missing={stats.get('missing')}")
    print(f"dwg measure: reader bbox={box_line(bbox(read_points))} over {len(read_points)} point(s)")
    # The same box without the block definitions. A reader that collects every block's own contents
    # drags their definition points into the box, and a drawing whose blocks are defined at the
    # origin then reports a box that starts at 0,0 while the file's own geometry starts elsewhere.
    # Two numbers, so an offset at the origin is explained rather than wondered about.
    entity_points = points_of(read.get("entities"))
    print(f"dwg measure: reader bbox of the model space alone={box_line(bbox(entity_points))} "
          f"over {len(entity_points)} point(s); the {len(read.get('blocks') or {})} block "
          f"definition(s) add {len(read_points) - len(entity_points)} point(s)")
    read_inserts = [e for e in (read.get("entities") or [])
                    if isinstance(e, dict) and e.get("type") == "INSERT"]
    for entity in read_inserts[:20]:
        print(f"dwg measure: reader insert block={entity.get('name') or '(unnamed)'} "
              f"at={entity.get('pts')} scale=({entity.get('scale')},{entity.get('yscale')}) "
              f"rotation={entity.get('rotation')}")
    if len(read_inserts) > 20:
        print(f"dwg measure: reader insert: and {len(read_inserts) - 20} more")

    # Everything below is the reader's own output, not this script's parse of the file. The two are
    # not the same list and must never be confused: on 20 December this block ran on the raw parse
    # because `entities` still held it, and the result was a morning of "the reader loses vertices"
    # and "4 walls against 1119" that were both the measurement talking to itself. The reader's
    # entities are scaled, filtered and block-aware; the raw parse's are none of those.
    entities = [e for e in (read.get("entities") or []) if isinstance(e, dict)]
    print(f"dwg measure: the reader's own entities: {len(entities)} of the {len(drawable)} drawn "
          f"in the file, and everything below is read from those")

    # --- which layer each wall comes from ------------------------------------
    # The shell lane found that when no layer matches the wall pattern the reader uses every
    # layer. His drawing carries 239 LINEs and 568 polylines across layers nobody here knows, so
    # the question is which layer the walls are actually built from, and whether the centre-line
    # and dimension layers are being paired into walls they are not. This prints the count per
    # layer and the layers behind each wall. It mirrors the reader's own selection - same pattern,
    # same fallback, same minimum length - and changes none of it: no rule here is tightened and
    # the fallback is left exactly as it is. A wall whose source index falls outside the mirror
    # prints as "?" instead of being guessed at.
    try:
        from continuum_mcp.programs.autodesk.tools import model as model_mod
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        print(f"dwg measure: per-layer walls not printed: the model module did not import: "
              f"{type(error).__name__}: {error}")
        return 0

    def segments_by_layer(items, layer_re):
        """The reader's own segments, with the layer kept in front of the pair.

        The reader now carries the layer itself (model._segments returns it with each segment), so
        this calls it rather than repeating its selection: one rule, one place, and a print that
        cannot drift away from what the reader actually did. A reader that returns bare pairs
        would still be read, with the layer empty and said as empty.
        """
        use_all = not any(layer_re.search(e.get("layer") or "") for e in items)
        segs = []
        for item in model_mod._segments(items, layer_re):
            if len(item) == 3:
                a, b, layer = item
            else:
                (a, b), layer = item, ""
            segs.append((str(layer or ""), a, b))
        return segs, use_all

    per_layer = {}
    for e in entities:
        if e.get("type") not in ("LINE", "LWPOLYLINE", "POLYLINE"):
            continue
        layer = e.get("layer") or ""
        row = per_layer.setdefault(layer, {"line": 0, "poly": 0, "segments": 0, "longest": 0.0})
        row["line" if e.get("type") == "LINE" else "poly"] += 1
    segs, use_all = segments_by_layer(entities, model_mod.WALL_LAYER)
    for layer, a, b in segs:
        row = per_layer.setdefault(layer, {"line": 0, "poly": 0, "segments": 0, "longest": 0.0})
        row["segments"] += 1
        row["longest"] = max(row["longest"], math.hypot(b[0] - a[0], b[1] - a[1]))
    matched = sorted({l for l in per_layer if model_mod.WALL_LAYER.search(l)})
    print(f"dwg measure: layers: {len(per_layer)} with line work; the wall pattern matches "
          f"{matched or 'nothing, so the reader uses every layer'}; "
          f"fallback={'yes' if use_all else 'no'}; {len(segs)} segment(s) of 1mm or more, "
          f"in mm (scale_to_mm={read.get('scale_to_mm')})")
    for layer in sorted(per_layer, key=lambda l: (-per_layer[l]["segments"], l)):
        row = per_layer[layer]
        print(f"dwg measure: layer={layer or '(none)'} LINE={row['line']} "
              f"POLYLINE={row['poly']} segments={row['segments']} "
              f"longest={row['longest']:.3f}mm")

    # The same runs from the reader's side, beside the raw parse's. For each of the file's longest
    # runs, what the reader made of that layer: how many points it kept and how long its longest path
    # on that layer came out, against what the raw length becomes at this scale. A polyline the file
    # draws at 184 units does not come back as a 57 mm segment unless vertices were lost, and that is
    # the difference between "his walls are short" and "the reader did not see them". Numbers only -
    # the points are counted, never printed.
    scale = float(read.get("scale_to_mm") or 1.0)
    reader_runs = {}
    for e in entities:
        if e.get("type") not in ("LINE", "LWPOLYLINE", "POLYLINE"):
            continue
        pts = [p for p in (e.get("pts") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) < 2:
            continue
        length = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
                     for i in range(len(pts) - 1))
        if e.get("closed") and len(pts) > 2:
            length += math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
        layer = str(e.get("layer") or "")
        best = reader_runs.get(layer)
        if best is None or length > best[0]:
            reader_runs[layer] = (length, len(pts), str(e.get("type")))
    for length, kind, layer, count in runs[:4]:
        seen = reader_runs.get(layer)
        if seen is None:
            print(f"dwg measure: reader run layer={layer or '(none)'} {kind} points={count} "
                  f"length={length:.3f} units -> the reader sees no line or polyline on this layer")
            continue
        seen_length, seen_points, seen_kind = seen
        print(f"dwg measure: reader run layer={layer or '(none)'} {kind} points={count} "
              f"length={length:.3f} units -> the reader's longest {seen_kind} on that layer "
              f"points={seen_points} path={seen_length:.3f}mm "
              f"(the raw length at this scale would be {length * scale:.3f}mm)")

    model = model_mod.recognize(entities)
    walls = model.get("walls") or []
    by_layer, layer_pairs = {}, {}
    for wall in walls:
        index = (wall.get("source") or {}).get("segments") or []
        pair = [segs[i][0] if isinstance(i, int) and 0 <= i < len(segs) else "?" for i in index]
        key = "|".join(sorted(set(pair))) or "(no segments)"
        layer_pairs[key] = layer_pairs.get(key, 0) + 1
        # Count the way the reader counts, so the two numbers can be compared: a wall belongs to the
        # layer the reader put on it (the first of its two segments), not to both. Counting both made
        # this print say "no" against the reader's own map on every run - a difference of definition
        # dressed up as a disagreement, which is worse than no check at all. The pair is still shown
        # beside it, because which two layers a wall was built from is the evidence.
        owner = str(wall.get("layer") or "") if wall.get("layer") is not None else (
            pair[0] if pair else "")
        by_layer[owner] = by_layer.get(owner, 0) + 1
    print(f"dwg measure: reader walls={len(walls)} by_layer={by_layer} "
          f"built_from_pairs={layer_pairs}")
    # The reader's own count, when it carries one, beside the count worked out here: two readings
    # of the same thing, and if they disagree that disagreement is the finding.
    reader_layers = model.get("wall_layers")
    if reader_layers is not None:
        same = {str(k): v for k, v in (reader_layers or {}).items()} == by_layer
        print(f"dwg measure: reader wall_layers={reader_layers} agrees_with_this_print="
              f"{'yes' if same else 'no'}")
    if walls:
        thickness = [w.get("thickness") for w in walls]
        print(f"dwg measure: reader wall thickness min={min(thickness)} max={max(thickness)} mm")

    # The page route is a second reader over the same file, and on 24 December the two of them
    # disagreed by a factor of fourteen: this one found 1119 walls, the page put 235 primitives on
    # the screen. Which reader a person sees is not a detail, so both are read here, from the same
    # bytes, and each says what it made of them.
    with open(dxf, "rb") as handle:
        print(f"dwg measure: dxf sha256={hashlib.sha256(handle.read()).hexdigest()}")
    try:
        from continuum_mcp.programs.unified import dxf_reader as page_reader
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        print(f"dwg measure: page reader could not be imported: {type(error).__name__}: {error}")
        return 0
    try:
        page = page_reader.read_dxf(dxf)
    except Exception as error:  # noqa: BLE001 - a refusal is a result too
        print(f"dwg measure: page reader refused: {type(error).__name__}: {error}")
        return 0
    counts = page.get("records") or {}
    named = " ".join(f"{k}={v.get('in_file')}" for k, v in sorted(counts.items()))
    print(f"dwg measure: page reader records={len(page.get('entities') or [])} {named}")
    print(f"dwg measure: page reader source={page.get('records_source')}")

    # The file's own census, so a gate's text says what the drawing is instead of what its name
    # suggests. A file called SLAB turned out to be 465 brick-sized blocks on layer B, a column
    # grid, 46 hatches and 4 incidental wall faces - and none of that is in the name. The unit
    # comes with the evidence that chose it, because "millimetres" and "metres" are a factor of
    # 1000 apart and the drawing that got it wrong had every word under one pixel.
    print(f"dwg measure: page reader units scale_mm={page.get('scale_mm')} "
          f"confidence={page.get('units_confidence')} basis={page.get('units_basis')}")
    items = [e for e in (page.get("entities") or []) if isinstance(e, dict)]
    kinds, layers = {}, {}
    for item in items:
        kinds[item.get("type")] = kinds.get(item.get("type"), 0) + 1
        layers[item.get("layer") or "(none)"] = layers.get(item.get("layer") or "(none)", 0) + 1
    print("dwg measure: census entities=" + str(len(items)) + " "
          + " ".join(f"{k}={v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:8]))
    print("dwg measure: census layers "
          + " ".join(f"{k}={v}" for k, v in sorted(layers.items(), key=lambda kv: -kv[1])[:10]))
    heights = sorted(h for h in (i.get("height") or 0 for i in items if i.get("type") == "text") if h)
    if heights:
        print(f"dwg measure: census words={len(heights)} height_mm min={heights[0]:.3f} "
              f"median={heights[len(heights) // 2]:.3f} max={heights[-1]:.3f}")
    rects = []
    for item in items:
        pts = item.get("pts") or ()
        if item.get("type") == "poly" and item.get("closed") and len(pts) in (4, 5):
            ring = pts[:4]
            try:
                rects.append(min(math.hypot(ring[(i + 1) % 4][0] - ring[i][0],
                                            ring[(i + 1) % 4][1] - ring[i][1]) for i in range(4)))
            except (TypeError, IndexError):
                continue
    if len(rects) >= 20:
        rects.sort()
        print(f"dwg measure: census repeated rectangles={len(rects)} short_side_mm "
              f"min={rects[0]:.1f} p5={rects[len(rects) // 20]:.1f} "
              f"median={rects[len(rects) // 2]:.1f} max={rects[-1]:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
