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

from . import model as _model
from .dxf_reader import DxfError, read_dxf

SCHEMA = "one-drawing/1"
SCHEMA_VERSION = 1
GENERATOR = "continuum-unified 0.1.0"

#: Section 2. Fixed strings: a new discipline is added by changing this table.
DISCIPLINES = {
    "A": "architectural", "S": "structural", "E": "electrical", "P": "plumbing", "H": "HVAC",
    "F": "finishes", "I": "infrastructure", "L": "site and landscape", "G": "annotation and grids",
    "X": "unknown or unplaced",
}

#: The package's own discipline names -> the contract's codes. `fire` has no code yet:
#: section 2 rule 1 says a discipline is added by changing the table, not by inventing a layer,
#: so fire protection lands on X until FP is added there.
DISCIPLINE_CODES = {"arch": "A", "struct": "S", "mech": "H", "plumb": "P", "elec": "E", "G": "G"}

#: The package's categories -> the contract's category vocabulary.
CATEGORY_CODES = {"wall": "WALL", "door": "DOOR", "window": "WINDOW", "column": "COLUMN", "beam": "BEAM",
                  "duct": "DUCT", "pipe": "PIPE", "tray": "CABLE_TRAY", "space": "ROOM", "grid": "GRID",
                  "text": "TEXT"}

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
    readings, sources, placements, model_notes_pdf = {}, [], [], []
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
        placements.append({"source_id": index, "origin": [0.0, 0.0, 0.0],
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

    decisions, objects, history, coverage = [], [], [], []
    by_layer = {}
    next_object = 1
    decision_id = 0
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
                   "props": {k: entity[k] for k in ("handle", "layer", "text", "name", "width", "depth", "angle")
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
        element["object_ids"] = sorted(set(ids))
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
        out.append(entity)
    return out


def build_model_from_document(document: dict) -> dict:
    """Derive the building elements from the document's object rows, and nothing else.

    The coordinates in the objects are already placed, so the rebuild takes a zero transform:
    the placement rows record what was applied, once, at import.
    """
    from .model import DEFAULTS, build_model
    placed = [s for s in document["sources"] if s["verdict"] != "refused"]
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
    return {"sources": per_source,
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


def model_of(document: dict) -> dict:
    """The element view of the document, in the shape the checks and the exporters take.

    This is a view, not a second copy: it holds the document's own element list.
    """
    return {"schema": _model.SCHEMA, "units": document["project"]["unit"],
            "project": {"name": document["project"]["name"]}, "levels": document["levels"],
            "elements": document["elements"], "grids": document["grids"],
            "sources": [{"id": s.get("tag") or s["filename"], "file": s["filename"], "sha256": s["sha256"],
                         "discipline": s.get("discipline") or "arch", "level": s.get("level") or "",
                         "entities": s.get("records_read") or 0,
                         "units_assumed": bool(s.get("unit_inferred")), "unsupported": {},
                         "bbox": None} for s in document["sources"]],
            "unrecognized": document["unrecognized"], "notes": document["notes"],
            "rules": document["rules"]}


def object_index(document: dict) -> dict:
    """object id -> the object, and element id -> the objects it came from."""
    return {"objects": {o["id"]: o for o in document["objects"]},
            "element_objects": {e["id"]: e.get("object_ids", []) for e in document["elements"]}}
