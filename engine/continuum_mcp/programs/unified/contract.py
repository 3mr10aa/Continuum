# SPDX-License-Identifier: GPL-3.0-or-later
"""The one-drawing contract, as a document.

`ONE-DRAWING-CONTRACT.md` (revision 13) decides the container: one JSON document is the
model, and the drawing is an export of it. This module builds that document and reads it
back. Everything else in the package - the checks, the report, IFC, BCF, OBJ, the viewer,
the DXF export - is generated from it, never from a second copy.

What the document carries, and where each part comes from:

    project        one origin, one unit, north, the project's own name
    sources        one row per file read: bytes, sha256, format, reader, verdict, counts
    placement      one row per source: the transform applied, or why it was not placed
    class_decisions one row per source layer: what we decided it was, and the rule that said so
    objects        one row per entity read, classified or not, with its geometry
    coverage       the ledger: per source and per type, records in and records read
    elements       the building elements derived from objects, each naming the objects it came from
    history        append-only: one insert row per object at import, and every later change
    exports        one row per export written, with its sha256 and what the format could not carry

The layer value on an object is `<DISCIPLINE>-<CATEGORY>-<SOURCE>`, from the ten discipline
codes of section 2. An object nothing could classify is not dropped and not guessed: it goes
on `X-UNKNOWN-<SOURCE>`. A source whose units could not be established is not placed: its
objects go on `X-UNPLACED-<SOURCE>` and it contributes no elements.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import struct
from pathlib import Path

from . import geometry as g
from . import model as _model
from .dxf_reader import DxfError, read_dxf
from .ifc_reader import IfcReadError, read_ifc
from .version import GENERATOR

SCHEMA = "one-drawing/1"
SCHEMA_VERSION = 1

#: Section 2. Fixed strings: a new discipline is added by changing this table.
DISCIPLINES = {
    "A": "architectural", "S": "structural", "E": "electrical", "P": "plumbing", "H": "HVAC",
    "F": "finishes", "I": "infrastructure", "L": "site and landscape", "G": "annotation and grids",
    "X": "unknown or unplaced",
}

#: The package's own discipline names -> the contract's codes. `fire` is added here because
#: fire protection is its own discipline in MEP work and the IFC types say so
#: (IFCFIRESUPPRESSIONTERMINAL/SEGMENT); before this it landed on X.
DISCIPLINE_CODES = {"arch": "A", "struct": "S", "mech": "H", "plumb": "P", "elec": "E", "fire": "F",
                    "G": "G"}

#: The package's categories -> the contract's category vocabulary.
#: `fitting` is an addition to this vocabulary, not an original code: 1,799 MEP elements in a
#: real Revit sample were drawn as bounding boxes because their IFC types had no category at
#: all, so their geometry was never read. One category, because a fitting is counted and not
#: measured along a length; duct against pipe belongs to the system, not to the count. It can
#: be removed if the contract should not carry it.
CATEGORY_CODES = {"wall": "WALL", "door": "DOOR", "window": "WINDOW", "column": "COLUMN", "beam": "BEAM",
                  "duct": "DUCT", "pipe": "PIPE", "tray": "CABLE_TRAY", "space": "ROOM", "grid": "GRID",
                  "text": "TEXT", "fitting": "FITTING"}

#: Reader entity types -> the contract's geom types.
GEOM_TYPES = {"line": "polyline", "poly": "polyline", "circle": "circle", "text": "text", "insert": "point"}

#: The reader's name and what it handles, recorded on every source row.
READER = "unified_bim.dxf_reader"
HANDLED_RECORDS = {"LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE", "TEXT", "MTEXT",
                   "ATTRIB", "INSERT", "VERTEX", "SEQEND",
                   # the PDF reader's page objects, which it does read
                   "RECT", "CURVE"}
STRUCTURAL_RECORDS = {"BLOCK", "ENDBLK", "SECTION", "ENDSEC", "EOF", "TABLE", "ENDTAB", "CLASS"}


# ----------------------------------------------------------------- primitives
def source_tag(drawing_id: str) -> str:
    """A short tag for the file an object came from: 'arch-L01' -> 'ARCHL01'."""
    return "".join(ch for ch in str(drawing_id).upper() if ch.isalnum())


def layer_value(discipline: str | None, category: str | None, tag: str, state: str = "classified") -> str:
    if state == "unplaced":
        return f"X-UNPLACED-{tag}"
    if state == "unknown" or not discipline or not category:
        return f"X-UNKNOWN-{tag}"
    return f"{discipline}-{category}-{tag}"


def blob(values) -> str:
    """Geometry as the contract encodes it: little-endian float64, base64 to travel in JSON."""
    return base64.b64encode(struct.pack(f"<{len(values)}d", *values)).decode("ascii")


def unblob(text: str) -> list:
    raw = base64.b64decode(text)
    return list(struct.unpack(f"<{len(raw) // 8}d", raw))


def geometry_of(entity: dict) -> list:
    """One entity -> the contract's geom rows (type + encoded coordinates)."""
    kind = entity["type"]
    pts = entity["pts"]
    if kind == "line":
        return [{"seq": 0, "type": "polyline",
                 "blob": blob([2.0, 0.0] + [c for p in pts[:2] for c in (p[0], p[1], 0.0)])}]
    if kind == "poly":
        flat = [float(len(pts)), 1.0 if entity.get("closed") else 0.0]
        for p in pts:
            flat += [p[0], p[1], 0.0]
        return [{"seq": 0, "type": "polyline", "blob": blob(flat)}]
    if kind == "circle":
        cx, cy = entity["center"]
        return [{"seq": 0, "type": "circle", "blob": blob([cx, cy, 0.0, entity["r"]])}]
    if kind == "text":
        text = entity.get("text", "")
        return [{"seq": 0, "type": "text", "blob": base64.b64encode(text.encode("utf-8")).decode("ascii")}]
    if kind == "insert":
        p = pts[0]
        return [{"seq": 0, "type": "point", "blob": blob([p[0], p[1], 0.0])}]
    return []


def bbox_of(entity: dict) -> list | None:
    pts = entity["pts"]
    if entity["type"] == "circle" and "center" in entity:
        cx, cy = entity["center"]
        r = entity["r"]
        return [round(cx - r, 1), round(cy - r, 1), round(cx + r, 1), round(cy + r, 1)]
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]


def _records_of(path: Path) -> dict:
    """The counts the file itself carries, read from its own text."""
    from .dxf_reader import records_of_text
    return records_of_text(path.read_text(encoding="cp1256", errors="replace"))


# ----------------------------------------------------------------- the document
def build_document(project: dict, generated_at: str = "") -> dict:
    """Read every drawing once, and build the one document."""
    readings, sources, placements, model_notes_pdf, ifc_products = {}, [], [], [], []
    decisions, objects, history, coverage = [], [], [], []
    placed = []
    for index, drawing in enumerate(project["drawings"], start=1):
        tag = source_tag(drawing["id"])
        path = Path(drawing["path"])
        row = {"id": index, "filename": path.name, "bytes": path.stat().st_size,
               "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
               "format": path.suffix.lstrip(".").lower(), "reader": READER,
               "imported_at": generated_at, "tag": tag,
               "discipline": drawing.get("discipline"), "level": drawing.get("level"),
               "drawing_id": drawing["id"]}
        if path.suffix.lower() == ".ifc":
            try:
                record = read_ifc(path)
            except IfcReadError as exc:
                row.update({"verdict": "refused", "records_in": None, "records_read": 0,
                            "refusal_reason": str(exc), "unit_declared": None, "unit_inferred": None,
                            "reader_exit_code": getattr(exc, "exit_code", 2)})
                sources.append(row)
                placements.append({"source_id": index, "origin": [0.0, 0.0, 0.0], "rotation_deg": 0.0,
                                   "scale": None, "method": "none", "tolerance_mm": None, "state": "unplaced",
                                   "reason": f"refused: {exc}"})
                continue
            # IFC states its own length unit (metres are common); it is converted, never assumed.
            unit = record.get("length_unit") or {}
            mm_per_unit = unit.get("mm_per_unit")
            row.update({"reader_exit_code": 0, "records_in": record["records"]["in_file"],
                        "records_read": record["records"]["read"],
                        "unit_declared": unit.get("source") if mm_per_unit else None,
                        "unit_inferred": None, "records": record["types"],
                        "records_note": "counted by IfcOpenShell in its own process",
                        "verdict": "full" if record["records"]["in_file"] == record["records"]["read"]
                                   and mm_per_unit else "partial"})
            sources.append(row)
            dx, dy = drawing.get("offset", [0, 0])
            placements.append({"source_id": index, "origin": [float(dx), float(dy), 0.0],
                               "rotation_deg": float(drawing.get("rotation", 0.0)), "scale": mm_per_unit,
                               "method": "declared" if mm_per_unit else "none", "tolerance_mm": None,
                               "state": "placed" if mm_per_unit else "unplaced",
                               "reason": None if mm_per_unit else
                               unit.get("reason") or "the IFC file declares no length unit"})
            for type_name, count in sorted(record["types"].items()):
                handled = 1 if type_name in IFC_HANDLED else 0
                coverage.append({"source_id": index, "type_name": type_name, "records_in": count,
                                 "records_read": count if handled else 0, "handled": handled,
                                 "note": None if handled else "named and not read: this product type has no "
                                                              "plan outline in the package's model"})
            if mm_per_unit:
                ifc_products.append((index, _ifc_in_mm(record, float(mm_per_unit), drawing), drawing))
            continue
        try:
            data = _model._read_any(drawing, project)
        except DxfError as exc:
            row.update({"verdict": "refused", "records_in": None, "records_read": 0,
                        "refusal_reason": str(exc), "unit_declared": None, "unit_inferred": None,
                        "reader_exit_code": getattr(exc, "exit_code", 2)})
            sources.append(row)
            placements.append({"source_id": index, "origin": [0.0, 0.0, 0.0], "rotation_deg": 0.0, "scale": None,
                               "method": "none", "tolerance_mm": None, "state": "unplaced",
                               "reason": f"refused: {exc}"})
            continue
        readings[drawing["id"]] = data
        # 1.3: a unit that is neither declared nor inferred from a rule the source shows leaves
        # the source unplaced. The package's reader marks an undeclared unit `units_assumed`.
        declared = None if data["units_assumed"] else str(data["insunits"])
        inferred = None
        if data["units_assumed"]:
            rule = project.get("unit_rules", {}).get(drawing["id"])
            if not rule and drawing.get("scale"):
                # a PDF carries no unit, but the caller's drawing scale is a rule the source shows
                rule = f"scale 1:{drawing['scale']}"
            inferred = f"inferred({rule})" if rule else None
        suffix = path.suffix.lower()
        if suffix == ".dxf":
            records, records_note = _records_of(path), None
        else:
            records = data.get("records") or {}
            records_note = (f"counted in {data['records_source']}" if records else
                            "this format exposes no per-type count; the ledger states that rather than a number")
        row.update({"reader_exit_code": data.get("exit_code", 0),
                    "records_in": sum(records.values()) if records else None,
                    "records_read": None,  # filled from the coverage rows below: file records read
                    "entities_expanded": len(data["entities"]),
                    "unit_declared": declared, "unit_inferred": inferred,
                    "records": records, "records_note": records_note})
        unread = {k: v for k, v in data["unsupported"].items() if v}
        placed_here = not (data["units_assumed"] and not inferred)
        partial_pages = bool(data.get("pages_total")) and len(data.get("pages_read") or []) < data["pages_total"]
        if data.get("pages_total"):
            row["pages_total"] = data["pages_total"]
            row["pages_read"] = data.get("pages_read") or []
            if len(row["pages_read"]) < row["pages_total"]:
                row["records_note"] = ((row.get("records_note") or "") + "; " if row.get("records_note") else "") + \
                    f"page {row['pages_read'][0]} of {row['pages_total']} read: a multi-page PDF is read one sheet at a time"
        model_notes_pdf.extend(data.get("notes") or [])
        partial_pages = bool(data.get("pages_total")) and len(data.get("pages_read") or []) < data["pages_total"]
        row["verdict"] = "partial" if (unread or not placed_here or data["units_assumed"] or not records
                                       or partial_pages) else "full"
        sources.append(row)
        offset = drawing.get("offset", [0, 0])
        placements.append({"source_id": index, "origin": [float(offset[0]), float(offset[1]), 0.0],
                           "rotation_deg": float(drawing.get("rotation", 0.0)),
                           "scale": data["scale_mm"],
                           "method": "declared" if declared else ("inferred" if inferred else "none"),
                           "tolerance_mm": 0.1,
                           "state": "placed" if placed_here else "unplaced",
                           "reason": None if placed_here else
                           "the file declares no unit and no rule on the drawing establishes one"})
        if placed_here:
            placed.append(drawing)

    # The elements are built from the placed drawings only, and build_model moves each entity
    # in place, so the objects below carry building coordinates while the transform is recorded
    # once on the placement row.
    placed_project = {**project, "drawings": placed}
    model = _model.build_model(placed_project, readings=readings)

    ifc_elements = []
    _ifc_objects_and_elements(ifc_products, objects, decisions, ifc_elements, generated_at, project["levels"])
    model["elements"].extend(ifc_elements)
    _host_ifc_openings(model["elements"])  # against every wall, whichever file drew it
    _model.mark_reference_columns(model)
    by_layer = {}
    # DXF rows continue after the IFC rows: restarting at 1 gave two objects the same id, and
    # `decisions[id - 1]` then answered with the IFC decision, filing every DXF wall as unknown
    next_object = len(objects) + 1
    decision_id = len(decisions)
    for source in sources:
        drawing = next((d for d in project["drawings"] if source_tag(d["id"]) == source["tag"]), None)
        if drawing is None or drawing["id"] not in readings:
            coverage.append({"source_id": source["id"], "type_name": "*", "records_in": None, "records_read": 0,
                             "handled": 0,
                             "note": f"the file was refused: {source.get('refusal_reason') or 'not read'}"})
            continue
        data = readings[drawing["id"]]
        state = next(p for p in placements if p["source_id"] == source["id"])["state"]
        classify = _model._classifier(project["layers"])
        for entity in data["entities"]:
            src_layer = entity["layer"]
            key = (source["id"], src_layer)
            if key not in by_layer:
                category, discipline, rule = classify(src_layer)
                decision_id += 1
                from_drawing = discipline is None and category is not None
                code = DISCIPLINE_CODES.get(discipline or drawing["discipline"])
                cat_code = CATEGORY_CODES.get(category or "")
                if state == "unplaced":
                    decided = ("X", "UNPLACED", "none:unplaced", f"the source is not placed: {src_layer}")
                elif category is None or code is None or cat_code is None:
                    decided = ("X", "UNKNOWN", "none:unclassified", f"no rule classified layer {src_layer!r}")
                else:
                    evidence = f"layer {src_layer!r} matched /{rule}/"
                    if from_drawing:
                        evidence += f"; the discipline is the source's own ({drawing['discipline']})"
                    decided = (code, cat_code, f"by-name:{rule}", evidence)
                decisions.append({"id": decision_id, "source_id": source["id"], "src_layer": src_layer,
                                  "discipline": decided[0], "category": decided[1], "rule": decided[2],
                                  "evidence": decided[3], "decided_by": "unified_bim.layer_rules",
                                  "decided_at": generated_at})
                by_layer[key] = decision_id
            decision = decisions[by_layer[key] - 1]
            layer = layer_value(decision["discipline"], decision["category"], source["tag"],
                                state if state == "unplaced" else
                                ("unknown" if decision["discipline"] == "X" and decision["category"] == "UNKNOWN"
                                 else "classified"))
            row = {"id": next_object, "source_id": source["id"], "class_decision_id": decision["id"],
                   "layer": layer, "kind": entity["type"].upper(), "subtype": entity.get("parent"),
                   "bbox": bbox_of(entity), "created_at": generated_at, "modified_at": generated_at,
                   "deleted_at": None, "geom": geometry_of(entity),
                   "props": {k: entity[k] for k in ("handle", "layer", "text", "name", "width", "depth", "angle",
                                                    "space")
                             if k in entity and entity[k] not in (None, "")}}
            row["props"]["src_layer"] = src_layer
            if entity["type"] == "text" and entity["pts"]:
                row["props"]["at"] = [round(entity["pts"][0][0], 1), round(entity["pts"][0][1], 1)]
            if "center" in entity:
                row["props"]["center"] = [round(entity["center"][0], 1), round(entity["center"][1], 1)]
            if "r" in entity:
                row["props"]["r"] = entity["r"]
            if "parent" in entity:
                row["props"]["parent"] = entity["parent"]
            objects.append(row)
            history.append({"id": len(history) + 1, "object_id": next_object, "op": "insert",
                            "tx_at": generated_at, "tx_to": None, "actor": f"reader:{READER}",
                            "before": None,
                            "after": {k: row[k] for k in ("id", "source_id", "class_decision_id", "layer", "kind")}})
            next_object += 1

        records = source.get("records") or {}
        unread = data["unsupported"]
        for type_name in sorted(set(records) | set(unread)):
            in_file = records.get(type_name, 0)
            handled = 0 if type_name not in HANDLED_RECORDS else 1
            read = in_file - unread.get(type_name, 0) if handled else 0
            coverage.append({"source_id": source["id"], "type_name": type_name, "records_in": in_file,
                             "records_read": max(read, 0), "handled": handled,
                             "note": None if handled else "named and not read"})
        if not records:
            coverage.append({"source_id": source["id"], "type_name": "*", "records_in": None,
                             "records_read": source.get("entities_expanded") or 0, "handled": 1,
                             "note": "this format does not report a per-type count"})
        rows = [c for c in coverage if c["source_id"] == source["id"]]
        source["records_read"] = sum(c["records_read"] or 0 for c in rows)
        if source.get("records_in") is not None and source["records_read"] != source["records_in"]:
            source["verdict"] = "partial"  # a count that looks complete is the failure

    _link_elements(document_sources=sources, document_objects=objects, model=model)

    document = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "generator": GENERATOR,
        "generated_at": generated_at,
        "project": {"id": 1, "name": project["name"], "unit": "mm", "epsg": None, "north_deg": None,
                    "origin": [0.0, 0.0, 0.0], "created_at": generated_at},
        "rules": project.get("rules", {}),
        "vocabulary": {"disciplines": DISCIPLINES,
                       "categories_used": sorted({d["category"] for d in decisions if d["category"]}),
                       "note": "the ten codes of section 2; a category appears here once an object carries it"},
        "sources": sources, "placement": placements, "class_decisions": decisions,
        "objects": objects, "coverage": coverage, "history": history, "exports": [],
        "elements": model["elements"], "levels": model["levels"], "grids": model["grids"],
        "unrecognized": model["unrecognized"], "notes": model["notes"] + model_notes_pdf,
    }
    return document


IFC_HANDLED = {"IFCPRODUCT", "IFCWALL", "IFCWALLSTANDARDCASE", "IFCCOLUMN", "IFCBEAM", "IFCDOOR",
               "IFCWINDOW", "IFCSLAB", "IFCSPACE", "IFCDUCTSEGMENT", "IFCPIPESEGMENT",
               "IFCCABLECARRIERSEGMENT", "IFCFOOTING", "IFCSTAIR", "IFCMEMBER", "IFCPLATE",
               "IFCOPENINGELEMENT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY", "IFCPROJECT",
               "IFCRELAGGREGATES", "IFCRELCONTAINEDINSPATIALSTRUCTURE", "IFCRELVOIDSELEMENT",
               "IFCRELFILLSELEMENT", "IFCRELDEFINESBYPROPERTIES", "IFCPROPERTYSET",
               "IFCPROPERTYSINGLEVALUE", "IFCPRODUCTDEFINITIONSHAPE", "IFCSHAPEREPRESENTATION",
               "IFCEXTRUDEDAREASOLID", "IFCARBITRARYCLOSEDPROFILEDEF", "IFCCIRCLEPROFILEDEF",
               "IFCRECTANGLEPROFILEDEF", "IFCPOLYLINE", "IFCAXIS2PLACEMENT2D", "IFCAXIS2PLACEMENT3D",
               "IFCLOCALPLACEMENT", "IFCGEOMETRICREPRESENTATIONCONTEXT", "IFCSIUNIT",
               "IFCCARTESIANPOINT", "IFCDIRECTION", "IFCUNITASSIGNMENT", "IFCLABEL", "IFCTEXT",
               "IFCIDENTIFIER", "IFCREAL", "IFCINTEGER", "IFCBOOLEAN", "IFCLENGTHMEASURE",
               "IFCPROPERTYENUMERATEDVALUE", "IFCPROPERTYENUMERATION", "IFCDIMENSIONALEXPONENTS",
               "IFCMEASUREWITHUNIT", "IFCCONVERSIONBASEDUNIT", "IFCSHAPEASPECT", "IFCSTYLEDITEM",
               "IFCPRESENTATIONLAYERASSIGNMENT", "IFCRELASSOCIATESMATERIAL", "IFCMATERIAL",
               "IFCMATERIALLAYER", "IFCMATERIALLAYERSET", "IFCMATERIALLAYERSETUSAGE",
               "IFCBUILDINGELEMENTPROXY", "IFCMEPSEGMENT", "IFCFLOWSEGMENT", "IFCFLOWFITTING",
               "IFCRELASSIGNSTOGROUP", "IFCGROUP", "IFCSYSTEM", "IFCZONE", "IFCRELREFERENCEDINSPATIALSTRUCTURE"}

IFC_DISCIPLINE = {"wall": "A", "column": "S", "beam": "S", "slab": "S", "foundation": "S", "stair": "A",
                  "door": "A", "window": "A", "space": "A", "duct": "H", "pipe": "P", "tray": "E"}


def _long_axis(footprint):
    """start, end and width of an outline along its own long side, at any angle."""
    best = None
    for index, a in enumerate(footprint):
        b = footprint[(index + 1) % len(footprint)]
        if math.dist(a, b) < 1e-6:
            continue
        u = g.unit(g.sub(b, a))
        n = (-u[1], u[0])
        along = [g.dot(p, u) for p in footprint]
        across = [g.dot(p, n) for p in footprint]
        area = (max(along) - min(along)) * (max(across) - min(across))
        if best is None or area < best[0] - 1e-6:
            best = (area, u, n, min(along), max(along), min(across), max(across))
    _area, u, n, a0, a1, c0, c1 = best
    if c1 - c0 > a1 - a0:  # the long side is the other one
        u, n, a0, a1, c0, c1 = n, (-n[1], n[0]), c0, c1, -a1, -a0
    mid = (c0 + c1) / 2.0

    def point(s):
        return [round(u[0] * s + n[0] * mid, 1), round(u[1] * s + n[1] * mid, 1)]
    start, end = point(a0), point(a1)
    if (end[0], end[1]) < (start[0], start[1]):
        start, end = end, start
    return start, end, round(c1 - c0, 1)


#: the contract's one-letter codes back to the discipline names every other element carries
DISCIPLINE_NAMES = {"A": "arch", "S": "struct", "H": "mech", "P": "plumb", "E": "elec", "F": "fire"}


def _ifc_in_mm(record: dict, mm_per_unit: float, drawing: dict) -> dict:
    """The record's products in millimetres and in the project's coordinates."""
    move, _angle = _model._place(drawing)
    products = []
    for product in record["products"]:
        product = dict(product)
        if product.get("footprint"):
            product["footprint"] = [list(move((x * mm_per_unit, y * mm_per_unit)))
                                    for x, y in product["footprint"]]
            product["z0"] = float(product.get("z0") or 0.0) * mm_per_unit
            product["z1"] = float(product.get("z1") or 0.0) * mm_per_unit
        products.append(product)
    return {**record, "products": products}


def _level_of(z0: float, levels: list, fallback: str) -> str:
    """The storey an element stands on: the highest level at or just above its underside."""
    below = [lv for lv in levels if lv["elevation"] <= z0 + 500.0]
    return max(below, key=lambda lv: lv["elevation"])["id"] if below else fallback


def _host_openings(elements: list, hosts: dict):
    """IFC doors and windows: the wall the file says they fill, else the wall they overlap."""
    walls = {e["id"]: e for e in elements if e["category"] == "wall"}
    for e in elements:
        if e["category"] not in ("door", "window") or "ifc_host" not in e["props"]:
            continue  # DXF openings were hosted where they were read
        host = walls.get(hosts.get(e["id"]))
        if host is None:
            same = [w for w in walls.values() if w["level"] == e["level"]]
            scored = [(g.overlap_area(w["footprint"], e["footprint"]), w) for w in same
                      if g.is_convex(w["footprint"]) or g.is_convex(e["footprint"])]
            best = max(scored, key=lambda row: row[0], default=(0.0, None))
            host = best[1] if best[0] > 0 else None
        if host:
            u = g.unit(g.sub(host["props"]["end"], host["props"]["start"]))
            e["props"]["host"] = host["id"]
            e["props"]["offset"] = round(g.dot(g.sub(g.centroid(e["footprint"]), host["props"]["start"]), u), 1)


def _ifc_objects_and_elements(ifc_products, objects, decisions, elements_out, generated_at, levels=()):
    """An IFC file feeds the same document: one object and one element per product."""
    for source_id, record, drawing in ifc_products:
        decision_id = (decisions[-1]["id"] if decisions else 0) + 1
        decisions.append({"id": decision_id, "source_id": source_id, "src_layer": "*",
                          "discipline": "X", "category": "UNKNOWN", "rule": "by-name:IFC entity type",
                          "evidence": "the IFC entity type names the category; the source names the discipline",
                          "decided_by": "unified_bim.ifc_worker", "decided_at": generated_at})
        for product in record["products"]:
            category = product["category"]
            discipline = IFC_DISCIPLINE.get(category, "X")
            tag = source_tag(drawing["id"])
            layer = layer_value(discipline, CATEGORY_CODES.get(category, "UNKNOWN"), tag)
            footprint = product.get("footprint")
            object_id = (objects[-1]["id"] if objects else 0) + 1
            geom = []
            if footprint:
                flat = [float(len(footprint)), 1.0]
                for x, y in footprint:
                    flat += [x, y, 0.0]
                geom = [{"seq": 0, "type": "polyline", "blob": blob(flat)}]
            objects.append({"id": object_id, "source_id": source_id, "class_decision_id": decision_id,
                            "layer": layer, "kind": product["type"], "subtype": product.get("storey") or None,
                            "bbox": ([min(p[0] for p in footprint), min(p[1] for p in footprint),
                                      max(p[0] for p in footprint), max(p[1] for p in footprint)]
                                     if footprint else None),
                            "created_at": generated_at, "modified_at": generated_at, "deleted_at": None,
                            "geom": geom, "props": {"handle": product["guid"], "name": product["name"],
                                                    "src_layer": "*", "storey": product.get("storey"),
                                                    "representation": product.get("representation"),
                                                    "geometry": product.get("method"),
                                                    **({"defeated": product["defeated"]}
                                                       if product.get("defeated") else {})}})
            if not footprint:
                continue
            z0, z1 = product.get("z0", 0.0), product.get("z1", 0.0)
            props = {}
            if category in ("wall", "beam", "duct", "pipe", "tray"):
                start, end, width = _long_axis(footprint)
                props = {"start": start, "end": end,
                         "thickness" if category == "wall" else "width": width}
                if category == "pipe":
                    props["diameter"] = width
                if category != "wall":
                    props["depth"] = round(z1 - z0, 1)
            if category in ("door", "window"):
                start, end, _thick = _long_axis(footprint)
                props = {"host": None, "offset": 0.0, "width": round(math.dist(start, end), 1),
                         "ifc_host": product.get("host") or ""}
            level = _level_of(z0, list(levels), drawing.get("level") or "")
            elements_out.append({"id": f"{drawing['id']}:{category}:{product['guid']}", "category": category,
                                 "discipline": DISCIPLINE_NAMES.get(discipline, drawing.get("discipline") or "arch"),
                                 "level": level,
                                 "footprint": [[round(p[0], 1), round(p[1], 1)] for p in footprint],
                                 "z0": round(z0, 1), "z1": round(z1, 1),
                                 "source": {"drawing": drawing["id"], "layer": "*", "handle": product["guid"],
                                            "handles": [product["guid"]], "rule": "by-name:IFC entity type"},
                                 "assumed": [], "inferred": [{"fact": "category",
                                                              "why": f"the IFC entity type is {product['type']}"}]
                                 + ([{"fact": "footprint", "why": "the plan outline is the "
                                      + product["method"]}] if "bounding box" in (product.get("method") or "")
                                    or "swept disk" in (product.get("method") or "") else []),
                                 "props": props, "object_ids": [object_id], "layer": layer})


def _host_ifc_openings(elements: list):
    hosts = {e["id"]: f"{e['source']['drawing']}:wall:{e['props']['ifc_host']}"
             for e in elements if e["category"] in ("door", "window") and e["props"].get("ifc_host")}
    _host_openings(elements, hosts)


def _link_elements(document_sources, document_objects, model):
    """Give every element its layer value and the object ids it was derived from."""
    handles = {}
    for obj in document_objects:
        handle = obj["props"].get("handle")
        if handle:
            handles[(obj["source_id"], handle)] = obj["id"]
    tag_of_source = {s["id"]: s["tag"] for s in document_sources}
    for element in model["elements"]:
        source_id = next((s["id"] for s in document_sources if s["tag"] == source_tag(element["source"]["drawing"])), None)
        ids = []
        for handle in element["source"].get("handles") or [element["source"].get("handle")]:
            if handle and (source_id, handle.split("#")[0]) in handles:
                ids.append(handles[(source_id, handle.split("#")[0])])
        if not element.get("object_ids"):
            element["object_ids"] = sorted(set(ids))
        if not element.get("layer"):
            element["layer"] = layer_value(DISCIPLINE_CODES.get(element["discipline"]),
                                           CATEGORY_CODES.get(element["category"]),
                                           tag_of_source.get(source_id, "?"))


def entities_of(document: dict, source_id: int) -> list:
    """The document's objects of one source, back in the shape the element derivation takes.

    This is the other half of the contract's promise: the objects carry the geometry, so the
    building elements can be derived from the document alone, with no drawing beside it.
    """
    from .dxf_reader import _arc_points
    out = []
    for obj in document["objects"]:
        if obj["source_id"] != source_id or obj["deleted_at"]:
            continue
        props = obj.get("props") or {}
        entity = {"type": None, "layer": props.get("src_layer", "0"), "handle": props.get("handle", ""),
                  "closed": False, "pts": []}
        geom = obj["geom"][0] if obj["geom"] else None
        if geom is None:
            continue
        if geom["type"] == "polyline":
            values = unblob(geom["blob"])
            count, closed = int(values[0]), bool(int(values[1]))
            entity.update({"type": "poly", "closed": closed,
                           "pts": [(values[2 + 3 * i], values[3 + 3 * i]) for i in range(count)]})
        elif geom["type"] == "circle":
            cx, cy, _cz, radius = unblob(geom["blob"])
            center = tuple(props.get("center") or (cx, cy))
            entity.update({"type": "circle", "closed": True, "center": center, "r": radius,
                           "pts": _arc_points(center[0], center[1], radius, 0, 2 * math.pi)[:-1]})
        elif geom["type"] == "text":
            entity.update({"type": "text", "text": base64.b64decode(geom["blob"]).decode("utf-8"),
                           "pts": [tuple(props.get("at") or (0.0, 0.0))]})
        elif geom["type"] == "point":
            x, y, _z = unblob(geom["blob"])
            entity.update({"type": "insert", "pts": [(x, y)]})
            for key in ("name", "width", "depth", "angle", "center", "parent"):
                if key in props:
                    entity[key] = tuple(props[key]) if key == "center" else props[key]
        else:
            continue
        if "parent" in props and entity["type"] != "insert":
            entity["parent"] = props["parent"]
        if props.get("space"):
            entity["space"] = props["space"]
        out.append(entity)
    return out


def build_model_from_document(document: dict) -> dict:
    """Derive the building elements from the document's object rows, and nothing else.

    The coordinates in the objects are already placed, so the rebuild takes a zero transform:
    the placement rows record what was applied, once, at import.
    """
    from .model import DEFAULTS, build_model
    # IFC sources do not go through the 2D derivation: their elements are read from the products
    # and are carried in the document, so they are taken as they are and the rest is derived.
    ifc_tags = {s.get("tag") for s in document["sources"] if (s.get("format") or "").lower() == "ifc"}
    placed = [s for s in document["sources"] if s["verdict"] != "refused" and s.get("tag") not in ifc_tags]
    state = {p["source_id"]: p["state"] for p in document["placement"]}
    drawings, readings = [], {}
    for source in placed:
        if state.get(source["id"]) != "placed":
            continue
        drawing_id = source.get("drawing_id") or source["filename"]
        drawings.append({"id": drawing_id, "path": "", "discipline": source.get("discipline") or "arch",
                         "level": source.get("level") or document["levels"][0]["id"],
                         "offset": [0.0, 0.0], "rotation": 0.0, "unit_mm": 1.0})
        readings[drawing_id] = {"entities": entities_of(document, source["id"]), "sha256": source["sha256"],
                                "file": source["filename"], "units_assumed": False, "scale_mm": 1.0,
                                "insunits": 4, "unsupported": {}}
    project = {"name": document["project"]["name"], "levels": document["levels"], "layers": [],
               "defaults": DEFAULTS, "rules": document.get("rules", {}), "drawings": drawings}
    model = build_model(project, readings=readings)
    _link_elements(document_sources=document["sources"], document_objects=document["objects"], model=model)
    model["elements"].extend(e for e in document.get("elements", [])
                             if source_tag(e["source"]["drawing"]) in ifc_tags)
    _host_ifc_openings(model["elements"])
    _model.mark_reference_columns(model)
    return model


def ledger(document: dict) -> dict:
    """The ledger, as the contract's section 4 states it: nothing passes unread or unnamed."""
    per_source = {}
    for source in document["sources"]:
        rows = [c for c in document["coverage"] if c["source_id"] == source["id"]]
        unread = {c["type_name"]: c["records_in"] for c in rows if not c["handled"] and c["records_in"]}
        per_source[source["id"]] = {"filename": source["filename"], "verdict": source["verdict"],
                                    "records_in": source.get("records_in"), "records_read": source.get("records_read"),
                                    "records_note": source.get("records_note"),
                                    "unread": unread, "refusal_reason": source.get("refusal_reason")}
    derivation = document.get("derivation") or {"lost": [], "gained": []}
    return {"sources": per_source,
            "derivation": {"lost": len(derivation.get("lost") or []),
                           "lost_ids": [x["id"] for x in derivation.get("lost") or []],
                           "gained": len(derivation.get("gained") or [])},
            "objects": len(document["objects"]),
            "objects_unclassified": sum(1 for o in document["objects"] if o["layer"].startswith("X-UNKNOWN-")),
            "objects_unplaced": sum(1 for o in document["objects"] if o["layer"].startswith("X-UNPLACED-")),
            "elements": len(document["elements"])}


def write_document(document: dict, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def load_document(path) -> dict:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{path.name}: schema is {data.get('schema')!r}, expected {SCHEMA!r}")
    for key in ("project", "sources", "objects", "elements", "levels"):
        if key not in data:
            raise ValueError(f"{path.name}: no {key!r} in the document")
    for key, default in (("grids", []), ("unrecognized", {}), ("notes", []), ("rules", {}),
                         ("coverage", []), ("class_decisions", []), ("placement", []), ("history", []),
                         ("exports", [])):
        data.setdefault(key, default)
    return data


#: Why an element that was in the document is not produced by its objects any more.
DERIVATION_REASONS = {
    "wall": "its two faces are no longer within the wall thickness range, so they do not describe a wall",
    "door": "the wall this opening was hosted by is not in the model any more",
    "window": "the wall this opening was hosted by is not in the model any more",
    "column": "the closed outline this column was read from is not in the document any more",
    "beam": "the pair of faces this run was read from is not in the document any more",
    "duct": "the line this run was read from is not in the document any more",
    "pipe": "the line this run was read from is not in the document any more",
    "tray": "the line this run was read from is not in the document any more",
    "space": "the closed outline this room was read from is not in the document any more",
}
DEFAULT_DERIVATION_REASON = "its objects changed and no longer describe this element"


def model_of(document: dict) -> dict:
    """The building, derived from the document's object rows - the shape the exporters take.

    The elements are derived here rather than read from `document["elements"]`, so an edit to
    an object row reaches every output. `document["elements"]` is the record of the last
    derivation, kept so the file can be read without re-deriving it.
    """
    model = build_model_from_document(document)
    model["units"] = document["project"]["unit"]
    model["notes"] = model.get("notes", []) + [n for n in document.get("notes", []) if n not in model.get("notes", [])]
    return model


def reconcile(document: dict, model: dict, checked_at: str = "") -> dict:
    """What the last derivation produced, against what the document says it had.

    A person editing an object row can take a wall's two faces out of pairing range. The wall
    is then not produced, and it must not disappear quietly: it is named here with the objects
    it came from and the reason, and the ledger and the report carry it.
    """
    stored = {e["id"]: e for e in document.get("elements", [])}
    derived = {e["id"]: e for e in model.get("elements", [])}
    lost = [{"id": eid, "category": stored[eid]["category"], "objects": stored[eid].get("object_ids", []),
             "reason": DERIVATION_REASONS.get(stored[eid]["category"], DEFAULT_DERIVATION_REASON)}
            for eid in sorted(stored) if eid not in derived]
    gained = sorted(eid for eid in derived if eid not in stored)
    return {"checked_at": checked_at, "lost": lost, "gained": gained}


def object_index(document: dict) -> dict:
    """object id -> the object, and element id -> the objects it came from."""
    return {"objects": {o["id"]: o for o in document["objects"]},
            "element_objects": {e["id"]: e.get("object_ids", []) for e in document["elements"]}}
