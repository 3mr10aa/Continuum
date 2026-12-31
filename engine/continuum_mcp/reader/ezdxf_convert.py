# SPDX-License-Identifier: GPL-3.0-or-later
"""Read a DXF with ezdxf, every entity type it carries, and say what was not read.

The reader's own DXF parser is a hand-written one: it reads the group codes it knows and names
the rest. ezdxf reads the format the way the format is defined, including the parts a hand parser
gets wrong (a SOLID's corner order, an INSERT's transform with a negative scale, a SPLINE's
control points, a HATCH's boundary paths). This module is the conversion between the two: ezdxf's
document in, the reader's primitive schema out, so the rest of the reader does not know which
parser produced the primitives.

Two rules, and they are the reason this file exists at all:

* **Every entity ezdxf can hand over is converted, or counted with a reason.** A type that is
  neither is a silence, and a silence in a corpus of drawings is a drawing that reads as empty.
* **An approximation says it is one.** An ELLIPSE becomes a polyline, a SPLINE is flattened by
  ezdxf: both carry `approximated` with the tolerance, because a curve that became 64 segments is
  not the same number of millimetres as the curve.

Units are the file's, converted once at the end: `$INSUNITS` decides the factor, and a file that
declares none is read in millimetres and says so (`units_source`), exactly as the hand parser does.
"""
from __future__ import annotations

from pathlib import Path

#: ezdxf entity type -> what this converter does with it. A type not in here and not converted
#: below is counted in `unsupported` by name, never dropped.
CONVERTED = {
    "LINE": "line", "LWPOLYLINE": "poly", "POLYLINE": "poly", "ARC": "arc", "CIRCLE": "circle",
    "ELLIPSE": "ellipse", "SPLINE": "spline", "POINT": "point", "SOLID": "solid",
    "TRACE": "solid", "3DFACE": "face", "HATCH": "hatch", "TEXT": "text", "MTEXT": "text",
    "ATTRIB": "text", "INSERT": "insert", "DIMENSION": "dimension", "LEADER": "leader",
    "MLINE": "poly", "MULTILEADER": "leader", "XLINE": "line", "RAY": "line",
}

#: The types that are not geometry on a plan and are named as such rather than converted.
NOT_GEOMETRY = {
    "IMAGE": "a raster reference: the pixels are not in the DXF, only the path to them",
    "WIPEOUT": "a mask that hides what is behind it, not a shape in the drawing",
    "VIEWPORT": "a window onto the model on a sheet, not part of the drawing",
    "ATTDEF": "the template of a field, not a value the drawing states",
    "SEQEND": "the end of a POLYLINE's vertices",
    "VERTEX": "a vertex of the POLYLINE it belongs to",
    "ACAD_PROXY_ENTITY": "an object written by a program that did not publish its format",
    "REGION": "a solid model region: its boundary is not in the record",
    "BODY": "a solid model body: its boundary is not in the record",
    "3DSOLID": "a solid model body: its boundary is not in the record",
}

#: How many segments a curve becomes when it has to become one, and why that number.
CURVE_SEGMENTS = 64


class EzdxfReadError(Exception):
    """A file neither ezdxf's reader nor its recovery reader could load, named with both errors."""


def _pairs(text: str) -> list[tuple[int, str, int]]:
    """The DXF group stream as (code, value, line number), one entry per code/value pair."""
    lines = text.splitlines()
    out = []
    index = 0
    while index + 1 < len(lines):
        code_line = lines[index].strip()
        try:
            code = int(code_line)
        except ValueError:
            index += 1
            continue
        out.append((code, lines[index + 1], index + 1))
        index += 2
    return out


def _salvage(path) -> tuple[str, list[dict]]:
    """The file's text with its damaged records dropped, and the list of what was dropped.

    A record in a DXF table starts with its type (code 0) and then its handle (code 5). 26-3 has
    a record whose second code is 331 - a pointer where a handle belongs - and ezdxf stops the
    whole load on it, twice: strictly and in recovery. One damaged table record is not a reason
    to read nothing, and it is not a reason to read silently either: the record is named by its
    type, its first codes and its line, removed from a copy of the text, and the rest of the file
    is read. The file itself is never touched.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    pairs = _pairs(text)
    damage: list[dict] = []
    drop: set[int] = set()
    section = None
    # A SORTENTSTABLE is the draw-order table: a list of (entity handle 331, sort handle 5) pairs.
    # 26-3 carries one with 2,141 tags in which most of the 331s have no 5 after them, and ezdxf
    # stops the whole load on it - twice, strictly and in recovery. Draw order is not geometry:
    # dropping that one record loses which line is drawn on top of which, and nothing else. It is
    # dropped by name, with the counts that show how damaged it was.
    section = None
    for index, (code, value, line) in enumerate(pairs):
        if code == 0 and value.strip() == "SECTION":
            section = pairs[index + 1][1].strip() if index + 1 < len(pairs) else None
            continue
        if code == 0 and value.strip() == "ENDSEC":
            section = None
            continue
        if code == 0 and value.strip() == "SORTENTSTABLE":
            end = index + 1
            while end < len(pairs) and pairs[end][0] != 0:
                end += 1
            record = pairs[index:end]
            entries = sum(1 for code_, _v, _l in record if code_ == 331)
            sort_handles = sum(1 for code_, _v, _l in record if code_ == 5)
            if entries and sort_handles < entries:
                for position in range(index, end):
                    drop.add(position)
                damage.append({"record": "SORTENTSTABLE", "line": line,
                               "expected": "a code 5 sort handle after every code 331",
                               "found": f"{entries} entity handles and {sort_handles} sort "
                                        f"handles, {entries - sort_handles} missing",
                               "section": section, "records_dropped": end - index,
                               "loss": "draw order (which entity is drawn on top), no geometry"})
    for index, (code, value, line) in enumerate(pairs):
        if code == 0 and value.strip() == "SECTION":
            section = pairs[index + 1][1].strip() if index + 1 < len(pairs) else None
            continue
        if code == 0 and value.strip() == "ENDSEC":
            section = None
            continue
        if code == 0 and section == "TABLES" and value.strip() not in ("TABLE", "ENDTAB"):
            following = pairs[index + 1] if index + 1 < len(pairs) else None
            # DIMSTYLE writes its handle as code 105, not 5 - the format says so - so a record
            # whose second code is 105 is correct, and dropping it takes the dimension styles
            # with it (603 records in 26-3 before this was noticed).
            valid_handle_codes = (5, 105)
            if following and following[0] not in valid_handle_codes:
                # The record has no handle where the format requires one. It is dropped, and the
                # drop is reported with the codes it actually carries.
                end = index + 1
                while end < len(pairs) and pairs[end][0] != 0:
                    end += 1
                for position in range(index, end):
                    drop.add(position)
                damage.append({"record": value.strip(), "line": line,
                               "expected": "code 5 (handle)",
                               "found": f"code {following[0]} = {following[1].strip()[:40]}",
                               "section": section,
                               "records_dropped": end - index})
    if not damage:
        return text, []
    kept = [pair for position, pair in enumerate(pairs) if position not in drop]
    rebuilt = "\n".join(f"{code}\n{value}" for code, value, _line in kept) + "\n"
    return rebuilt, damage


def _unit_factor(doc) -> tuple[float, str]:
    """The file's own unit as a millimetre factor, and where the answer came from."""
    from ezdxf import units

    try:
        insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    except Exception:
        insunits = 0
    if insunits:
        try:
            # ezdxf's own conversion, asked in the format's own codes: 4 is millimetres, so
            # conversion_factor(1, 4) is 25.4 for inches and conversion_factor(4, 4) is 1.0.
            # METER_FACTOR is a different table with a different meaning (it is metres per unit,
            # so its code 4 is 1000); reading one table as the other put a 1000x on every file.
            factor = float(units.conversion_factor(insunits, 4))
            if factor > 0:
                return factor, f"$INSUNITS={insunits} ({units.decode(insunits)})"
        except Exception:
            pass
    measurement = doc.header.get("$MEASUREMENT", None)
    if measurement == 1:
        return 1.0, "$MEASUREMENT=1 and no $INSUNITS: millimetres by the metric convention"
    if measurement == 0:
        return 25.4, "$MEASUREMENT=0 and no $INSUNITS: inches by the imperial convention"
    return 1.0, "no $INSUNITS and no $MEASUREMENT: read as millimetres, which is a statement about this reader, not about the file"


def _point(value, factor):
    return [round(float(value[0]) * factor, 4), round(float(value[1]) * factor, 4)]


def _text_of(entity) -> str:
    try:
        if entity.dxftype() == "MTEXT":
            return entity.plain_text() or ""
        return entity.dxf.get("text", "") or ""
    except Exception:
        return ""


def _convert(entity, factor, out, unsupported, depth, parent="", matrix=None):
    """One entity into the reader's schema, or into `unsupported` with a reason."""
    kind = entity.dxftype()
    handle = entity.dxf.get("handle", "")
    layer = entity.dxf.get("layer", "0")
    base = {"layer": layer, "handle": f"{parent}/{handle}" if parent else handle}
    if parent:
        base["parent"] = parent

    if kind == "LINE":
        start, end = entity.dxf.start, entity.dxf.end
        out.append({**base, "type": "line", "pts": [_point(start, factor), _point(end, factor)]})
        return
    if kind in ("XLINE", "RAY"):
        # An infinite line is drawn as the segment the file carries; the infinity is not a length.
        out.append({**base, "type": "line", "pts": [_point(entity.dxf.start, factor),
                                                    _point(entity.dxf.unitvector, factor)],
                    "infinite": kind})
        return
    if kind in ("LWPOLYLINE", "POLYLINE"):
        points = list(entity.get_points("xy") if kind == "LWPOLYLINE"
                      else [(v.dxf.location[0], v.dxf.location[1]) for v in entity.vertices])
        # LWPOLYLINE calls it `closed`; POLYLINE calls it `is_closed`. Asking the wrong one of the
        # two raises, and an exception here is a whole drawing that reads as unreadable.
        closed = getattr(entity, "closed", getattr(entity, "is_closed", False))
        out.append({**base, "type": "poly", "closed": bool(closed),
                    "pts": [_point(p, factor) for p in points]})
        return
    if kind == "MLINE":
        for index, line in enumerate(entity.virtual_entities()):
            _convert(line, factor, out, unsupported, depth, parent, matrix)
        return
    if kind == "CIRCLE":
        out.append({**base, "type": "circle", "center": _point(entity.dxf.center, factor),
                    "radius": round(float(entity.dxf.radius) * factor, 4)})
        return
    if kind == "ARC":
        out.append({**base, "type": "arc", "center": _point(entity.dxf.center, factor),
                    "radius": round(float(entity.dxf.radius) * factor, 4),
                    "start_angle": float(entity.dxf.start_angle),
                    "end_angle": float(entity.dxf.end_angle)})
        return
    if kind == "ELLIPSE":
        points = [_point(p, factor) for p in entity.flattening(0.5)]
        # An ELLIPSE is closed when its parameter sweep is the whole turn: start_param 0 and
        # end_param 2pi. An ellipse arc is the same record with a shorter sweep.
        sweep = abs(float(entity.dxf.get("end_param", 6.283185307179586))
                    - float(entity.dxf.get("start_param", 0.0)))
        out.append({**base, "type": "poly", "closed": sweep >= 6.283185307179586 - 1e-6,
                    "pts": points,
                    "approximated": f"ellipse as {len(points)} points, chord tolerance 0.5"})
        return
    if kind == "SPLINE":
        points = [_point(p, factor) for p in entity.flattening(0.5)]
        out.append({**base, "type": "poly", "closed": bool(entity.closed), "pts": points,
                    "approximated": f"spline flattened to {len(points)} points, chord tolerance 0.5"})
        return
    if kind == "POINT":
        out.append({**base, "type": "point", "pts": [_point(entity.dxf.location, factor)]})
        return
    if kind in ("SOLID", "TRACE"):
        # ezdxf hands the corners over in outline order; the raw group codes do not.
        points = [_point(v, factor) for v in entity.wcs_vertices()]
        out.append({**base, "type": "poly", "closed": True, "solid": True, "pts": points})
        return
    if kind == "3DFACE":
        out.append({**base, "type": "face",
                    "pts": [_point(entity.dxf.get(name), factor)
                            for name in ("vtx0", "vtx1", "vtx2", "vtx3")]})
        return
    if kind == "HATCH":
        for index, path in enumerate(entity.paths):
            points = []
            for edge in getattr(path, "edges", []) or []:
                for vertex in getattr(edge, "vertices", []) or []:
                    points.append(_point(vertex, factor))
            for vertex in getattr(path, "vertices", []) or []:
                points.append(_point(vertex, factor))
            if len(points) >= 3:
                out.append({**base, "type": "poly", "closed": True, "fill": True,
                            "handle": f"{base['handle']}/b{index}", "pts": points})
        return
    if kind in ("TEXT", "MTEXT", "ATTRIB"):
        text = _text_of(entity)
        point = entity.dxf.get("insert", (0, 0))
        # MTEXT carries its height in `char_height` and its angle in `rotation`; TEXT and ATTRIB
        # carry `height`. Asking one attribute name of all three raises on the ones that do not
        # have it, which is why the name is chosen rather than defaulted.
        height = entity.dxf.get("char_height", 0) if kind == "MTEXT" else entity.dxf.get("height", 0)
        out.append({**base, "type": "text", "text": text, "pts": [_point(point, factor)],
                    "height": round(float(height or 0) * factor, 4),
                    "rotation": float(entity.dxf.get("rotation", 0) or 0),
                    "empty": not text})
        return
    if kind == "INSERT":
        _expand_insert(entity, factor, out, unsupported, depth, base)
        return
    if kind == "DIMENSION":
        _convert_dimension(entity, factor, out, unsupported, base)
        return
    if kind in ("LEADER", "MULTILEADER"):
        # A LEADER's points are a property of the entity (`entity.vertices`), not a DXF attribute:
        # asking dxf.get for them raises, and an exception here is a leader that disappears.
        points = [_point(v, factor) for v in (getattr(entity, "vertices", []) or [])]
        out.append({**base, "type": "leader", "pts": points,
                    "annotation": "leader_graphics"})
        return
    reason = NOT_GEOMETRY.get(kind) or "no conversion is written for this entity type"
    unsupported[kind] = unsupported.get(kind, 0) + 1
    unsupported.setdefault("_reasons", {})[kind] = reason


def _expand_insert(entity, factor, out, unsupported, depth, base):
    """A block reference: its transform, then the block's entities in it."""
    from ezdxf.math import Matrix44

    if depth >= 8:
        unsupported["INSERT_DEPTH_CAP"] = unsupported.get("INSERT_DEPTH_CAP", 0) + 1
        return
    matrix = entity.matrix44()
    # One text per attribute, placed by the insert's own matrix. The ATTDEF that defines the
    # field is not drawn: its default is what the program offers, not what the drawing states.
    attributes = {}
    for attribute in getattr(entity, "attribs", []) or []:
        tag = attribute.dxf.get("tag", "")
        value = attribute.dxf.get("text", "") or ""
        attributes[tag] = value
        # An ATTRIB's insert is already in the drawing's own coordinates - ezdxf hands it
        # back that way - so the insert's matrix must not be applied again. Applying it moved
        # every attribute value twice its distance from the origin: on 26-3 the text
        # `E438E/A1` reading +18.00 was drawn at (38224.7, 38326.7) instead of
        # (19237.0, 19195.9), while its own INSERT stayed at (18987.7, 19130.8).
        placed = attribute.dxf.get("insert", (0, 0))
        out.append({"layer": attribute.dxf.get("layer", base["layer"]),
                    "handle": f"{base['handle']}/A{len(attributes)}", "parent": base["handle"],
                    "type": "text", "text": value, "pts": [_point(placed, factor)],
                    "height": round(float(attribute.dxf.get("height", 0) or 0) * factor, 4),
                    "rotation": float(attribute.dxf.get("rotation", 0) or 0),
                    "attrib_tag": tag, "attrib_of": base["handle"], "empty": not value})
    out.append({**base, "type": "insert", "name": entity.dxf.get("name", ""),
                "closed": False, "attributes": attributes,
                "pts": [_point(matrix.transform((0, 0, 0)), factor)],
                "scale_x": float(entity.dxf.get("xscale", 1) or 1),
                "scale_y": float(entity.dxf.get("yscale", 1) or 1),
                "rotation": float(entity.dxf.get("rotation", 0) or 0)})
    try:
        block = entity.doc.blocks[entity.dxf.name]
    except Exception:
        unsupported["INSERT_MISSING_BLOCK"] = unsupported.get("INSERT_MISSING_BLOCK", 0) + 1
        return
    for child in block:
        _convert(child, factor, out, unsupported, depth + 1, base["handle"], matrix)


def _convert_dimension(entity, factor, out, unsupported, base):
    """A dimension: its measurement, the factor that made it, and the text it shows."""
    try:
        measurement = float(entity.get_measurement())
    except Exception:
        measurement = None
    # DIMLFAC lives in the dimension's override dictionary, not on the entity's own DXF
    # attributes: it is a style value a dimension may carry or inherit from its dimstyle.
    try:
        dimlfac = float(entity.dim_style_override.get("dimlfac", 1.0) or 1.0)
    except Exception:
        try:
            dimlfac = float(entity.doc.dimstyles.get(entity.dxf.dimstyle).dxf.get("dimlfac", 1.0) or 1.0)
        except Exception:
            dimlfac = 1.0
    text = entity.dxf.get("text", "") or ""
    out.append({**base, "type": "dimension",
                "measurement": None if measurement is None else round(measurement * factor, 4),
                "dimlfac": dimlfac,
                "measurement_source": ("read from the dimension's own geometry"
                                       if measurement is not None else
                                       "the dimension states no measurable geometry"),
                "text": text, "text_override": text not in ("", "<>"),
                "pts": [_point(entity.dxf.get("defpoint", (0, 0)), factor)]})


def read_with_ezdxf(path) -> dict:
    """The whole file as the reader's primitives, with everything unread named."""
    import ezdxf

    path = Path(path)
    # Real drawings are not always valid DXF. 26-3 does not load strictly - ezdxf stops on
    # "Invalid sort handle code 331, expected 5" - and a converter that gives up there reads a
    # drawing that every CAD program opens as an unreadable file. The strict read is tried
    # first; if it fails, ezdxf's recovery reader is used and what it repaired is recorded, so
    # the recovery is a named fact about the file rather than a silent rescue.
    recovery = None
    damage: list[dict] = []
    doc = None
    try:
        doc = ezdxf.readfile(str(path))
    except Exception as strict_error:
        from ezdxf import recover

        try:
            doc, auditor = recover.readfile(str(path))
        except Exception as recovery_error:
            doc = None
            recovery_error_text = f"{type(recovery_error).__name__}: {recovery_error}"
        else:
            recovery = {
                "reason": f"{type(strict_error).__name__}: {strict_error}",
                "errors": len(auditor.errors), "fixes": len(auditor.fixes),
                "error_samples": [str(e).split("\n")[0] for e in auditor.errors[:5]],
            }
            recovery_error_text = None
        if doc is None:
            # A damaged record is not an unreadable drawing. The damaged records are named and
            # dropped from a copy, and the rest of the file is read: 26-3 is the corpus's own
            # dirty file, and its answer is what it could read plus where it was torn.
            salvaged, damage = _salvage(path)
            if not damage:
                raise EzdxfReadError(
                    f"{path.name} could not be read by ezdxf: {type(strict_error).__name__}: "
                    f"{strict_error}. The recovery reader failed too: {recovery_error_text}, and "
                    f"no damaged record was found to name. Nothing was converted, and no empty "
                    f"drawing is reported in its place.") from strict_error
            import tempfile

            with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False,
                                             encoding="utf-8") as handle:
                handle.write(salvaged)
                salvaged_path = handle.name
            try:
                doc = ezdxf.readfile(salvaged_path)
            except Exception as salvage_error:
                raise EzdxfReadError(
                    f"{path.name} has {len(damage)} damaged record(s) and could not be read even "
                    f"with them dropped: {type(salvage_error).__name__}: {salvage_error}. The "
                    f"recovery reader had failed with {recovery_error_text}.") from salvage_error
            finally:
                try:
                    Path(salvaged_path).unlink()
                except OSError:
                    pass
            recovery = {
                "reason": f"{type(strict_error).__name__}: {strict_error}",
                "errors": len(damage), "fixes": len(damage),
                "error_samples": [f"{d['record']} at line {d['line']}: {d['expected']} but found "
                                  f"{d['found']}" for d in damage],
            }
    factor, unit_source = _unit_factor(doc)
    out: list[dict] = []
    unsupported: dict = {}
    for entity in doc.modelspace():
        _convert(entity, factor, out, unsupported, 0)
    reasons = unsupported.pop("_reasons", {})
    return {
        "entities": out,
        "unsupported": unsupported,
        "unsupported_reasons": reasons,
        "counts": {"entities": len(out), "types": _types(out),
                   "unsupported_total": sum(unsupported.values())},
        "units": {"factor_to_mm": factor, "source": unit_source},
        "converted_types": sorted({e["type"] for e in out}),
        "reader": "ezdxf",
        "recovery": recovery,
        "damage": damage,
    }


def _types(entities):
    counts: dict[str, int] = {}
    for entity in entities:
        counts[entity["type"]] = counts.get(entity["type"], 0) + 1
    return counts
