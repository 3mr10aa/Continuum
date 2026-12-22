from __future__ import annotations

from pathlib import Path
from typing import Any
import math

import ezdxf
from ezdxf import recover

from ..models import (
    Certainty, DecisionRecord, EntityKind, PlanDocument, PlanEntity, SourceRef,
    Unit, source_name,
)
from ..units import to_mm, unit_from_dxf_insunits
from .dxf_recovery import RawRecord, expand_raw_records, parse_ascii_dxf


class DxfReadError(RuntimeError):
    """Raised when neither standards-based parsing nor conservative salvage succeeds."""


class InputUnitError(ValueError):
    """Input units are missing or ambiguous and require an explicit declaration/calibration."""


def _safe_json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "x") and hasattr(value, "y"):
        result = [float(value.x), float(value.y)]
        if hasattr(value, "z"):
            result.append(float(value.z))
        return result
    if isinstance(value, dict):
        return {str(k): _safe_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(v) for v in value]
    try:
        return str(value)
    except Exception:
        return repr(value)


def _matrix_list(insert: Any) -> list[float]:
    try:
        return [float(v) for row in insert.matrix44().rows() for v in row]
    except Exception:
        try:
            return [float(v) for v in insert.matrix44()]
        except Exception:
            return []


def _xy(point: Any, factor: float) -> list[float]:
    return [float(point[0]) * factor, float(point[1]) * factor]


def _xyz_to_wcs(entity: Any, point: Any) -> Any:
    try:
        ocs = entity.ocs()
        if ocs is not None:
            return ocs.to_wcs(point)
    except Exception:
        pass
    return point


def _source(path: Path, entity: Any, *, entity_id: str, layer: str,
            block_path: list[str], transform_chain: list[dict[str, Any]],
            original_entity: Any | None = None, layout_name: str | None = None) -> SourceRef:
    raw_entity = original_entity or entity
    try:
        raw_attrs = _safe_json(raw_entity.dxfattribs())
    except Exception:
        raw_attrs = {}
    raw_geometry: dict[str, Any] = {}
    try:
        raw_type = raw_entity.dxftype()
        if raw_type == "LWPOLYLINE":
            raw_geometry["vertices_xyseb"] = _safe_json(list(raw_entity.get_points("xyseb")))
        elif raw_type == "POLYLINE":
            raw_geometry["vertices"] = [
                {"location": _safe_json(v.dxf.location), "bulge": float(v.dxf.get("bulge", 0.0))}
                for v in raw_entity.vertices
            ]
        elif raw_type == "SPLINE":
            raw_geometry["control_points"] = _safe_json(list(raw_entity.control_points))
            raw_geometry["fit_points"] = _safe_json(list(raw_entity.fit_points))
            raw_geometry["knots"] = _safe_json(list(raw_entity.knots))
        elif raw_type == "HATCH":
            raw_geometry["path_count"] = len(raw_entity.paths)
            raw_geometry["path_types"] = [type(item).__name__ for item in raw_entity.paths]
        elif raw_type == "DIMENSION":
            try:
                raw_geometry["measurement_drawing_units"] = float(raw_entity.get_measurement())
            except Exception:
                pass
    except Exception as exc:
        raw_geometry["capture_warning"] = str(exc)
    if raw_geometry:
        raw_attrs = {"dxf_attributes": raw_attrs, "raw_geometry": raw_geometry}
    return SourceRef(
        file=source_name(path), entity_id=entity_id or None, layer=layer,
        original_entity_type=raw_entity.dxftype(), block_path=list(block_path),
        transform_chain=list(transform_chain), raw_dxf=raw_attrs, layout=layout_name,
    )


def _tessellate_bulges(vertices: list[Any], bulges: list[float], closed: bool,
                        factor: float, sagitta_mm: float = 0.5) -> list[list[float]]:
    """Approximate polyline bulge arcs with a bounded chord error; original bulges stay in raw_dxf."""
    if len(vertices) < 2:
        return [_xy(v, factor) for v in vertices]
    points: list[list[float]] = []
    segment_count = len(vertices) if closed else len(vertices) - 1
    for index in range(segment_count):
        start = vertices[index]
        end = vertices[(index + 1) % len(vertices)]
        sx, sy = float(start.x), float(start.y)
        ex, ey = float(end.x), float(end.y)
        bulge = bulges[index] if index < len(bulges) else 0.0
        points.append([sx * factor, sy * factor])
        if abs(bulge) < 1e-12:
            continue
        theta = 4.0 * math.atan(bulge)
        chord = math.hypot(ex - sx, ey - sy)
        if chord <= 1e-12 or abs(math.sin(theta / 2.0)) < 1e-12:
            continue
        radius = chord / (2.0 * abs(math.sin(theta / 2.0)))
        dx, dy = (ex - sx) / chord, (ey - sy) / chord
        perp_x, perp_y = -dy, dx
        offset = chord / (2.0 * math.tan(theta / 2.0))
        cx = (sx + ex) / 2.0 + math.copysign(1.0, bulge) * perp_x * offset
        cy = (sy + ey) / 2.0 + math.copysign(1.0, bulge) * perp_y * offset
        start_angle = math.atan2(sy - cy, sx - cx)
        max_sagitta = max(sagitta_mm / max(factor, 1e-12), 1e-6)
        if max_sagitta >= radius:
            max_step = abs(theta)
        else:
            max_step = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - max_sagitta / radius)))
        segments = max(2, min(4096, int(math.ceil(abs(theta) / max(max_step, 1e-6)))))
        for step in range(1, segments):
            angle = start_angle + theta * step / segments
            points.append([(cx + radius * math.cos(angle)) * factor,
                           (cy + radius * math.sin(angle)) * factor])
    if not closed:
        points.append([float(vertices[-1].x) * factor, float(vertices[-1].y) * factor])
    return points


def _as_plan_entity(entity: Any, path: Path, factor: float, *,
                    entity_id: str, layer: str, block_path: list[str],
                    transform_chain: list[dict[str, Any]],
                    original_entity: Any | None = None,
                    certainty: Certainty = Certainty.OBSERVED,
                    layout_name: str | None = None) -> PlanEntity | None:
    typ = entity.dxftype()
    src = _source(path, entity, entity_id=entity_id, layer=layer,
                  block_path=block_path, transform_chain=transform_chain,
                  original_entity=original_entity, layout_name=layout_name)
    attrs: dict[str, Any] = {
        "dxf_type": typ,
        "raw_handle": getattr(entity.dxf, "handle", None),
    }
    if typ == "LINE":
        return PlanEntity(EntityKind.LINE, src,
                          points=[_xy(entity.dxf.start, factor), _xy(entity.dxf.end, factor)],
                          certainty=certainty, attributes=attrs)
    if typ in {"LWPOLYLINE", "POLYLINE"}:
        if typ == "LWPOLYLINE":
            coords = list(entity.vertices_in_wcs())
            bulges = [float(p[2]) for p in entity.get_points("xyb")]
            closed = bool(entity.closed)
        else:
            coords = [_xyz_to_wcs(entity, v.dxf.location) for v in entity.vertices]
            bulges = [float(v.dxf.get("bulge", 0.0)) for v in entity.vertices]
            closed = bool(entity.is_closed)
        tessellated = _tessellate_bulges(coords, bulges, closed, factor)
        raw_polyline = original_entity if original_entity is not None else entity
        try:
            if raw_polyline.dxftype() == "LWPOLYLINE":
                raw_vertices = _safe_json(list(raw_polyline.get_points("xyseb")))
            else:
                raw_vertices = [{"location": _safe_json(v.dxf.location),
                                 "bulge": float(v.dxf.get("bulge", 0.0))}
                                for v in raw_polyline.vertices]
        except Exception:
            raw_vertices = []
        attrs.update({"closed": closed, "bulges": bulges,
                      "raw_vertices_dxf": raw_vertices,
                      "bulge_approximation": "0.5 mm max sagitta; original group values retained"})
        return PlanEntity(EntityKind.POLYLINE, src,
                          points=tessellated,
                          certainty=certainty, attributes=attrs)
    if typ == "CIRCLE":
        center = _xyz_to_wcs(entity, entity.dxf.center)
        return PlanEntity(EntityKind.CIRCLE, src, center=_xy(center, factor),
                          radius=float(entity.dxf.radius) * factor,
                          certainty=certainty, attributes=attrs)
    if typ == "ARC":
        center = _xyz_to_wcs(entity, entity.dxf.center)
        return PlanEntity(EntityKind.ARC, src, center=_xy(center, factor),
                          radius=float(entity.dxf.radius) * factor,
                          start_angle_deg=float(entity.dxf.start_angle),
                          end_angle_deg=float(entity.dxf.end_angle),
                          certainty=certainty, attributes=attrs)
    if typ in {"TEXT", "MTEXT", "ATTRIB"}:
        text = entity.dxf.text if typ in {"TEXT", "ATTRIB"} else entity.text
        if typ == "ATTRIB":
            attrs["attribute_tag"] = entity.dxf.get("tag", "")
        insert = entity.dxf.insert if entity.dxf.hasattr("insert") else (0, 0, 0)
        insert = _xyz_to_wcs(entity, insert)
        return PlanEntity(EntityKind.TEXT, src, points=[_xy(insert, factor)],
                          text=str(text), certainty=certainty, attributes=attrs)
    if typ == "DIMENSION":
        dim = entity.dxf
        points: list[list[float]] = []
        for name in ("defpoint", "defpoint2", "defpoint3"):
            if dim.hasattr(name):
                points.append(_xy(dim.get(name), factor))
        measurement = None
        try:
            measurement = float(entity.get_measurement())
        except Exception:
            try:
                measurement = float(dim.get("actual measurement", 0.0))
            except Exception:
                pass
        attrs.update({
            "dimension_type": int(dim.get("dimtype", 0)),
            "dimension_style": dim.get("dimstyle", "Standard"),
            "measurement_mm": measurement * factor if measurement is not None else None,
            "dimension_text": dim.get("text", ""),
            "rendered_geometry_block": dim.get("geometry", None),
        })
        return PlanEntity(EntityKind.DIMENSION, src, points=points,
                          text=str(dim.get("text", "")), certainty=Certainty.DERIVED,
                          attributes=attrs)
    if typ == "POINT":
        point = _xyz_to_wcs(entity, entity.dxf.location)
        return PlanEntity(EntityKind.POINT, src, points=[_xy(point, factor)],
                          certainty=certainty, attributes=attrs)
    if typ in {"SPLINE", "ELLIPSE"}:
        try:
            if typ == "SPLINE":
                coords = list(entity.flattening(max(0.5 / factor, 1e-6)))
            else:
                coords = list(entity.flattening(max(0.5 / factor, 1e-6)))
            attrs["approximation"] = "curve flattened for 2D inspection; original DXF attributes preserved"
            return PlanEntity(EntityKind.SPLINE if typ == "SPLINE" else EntityKind.ELLIPSE,
                              src, points=[_xy(p, factor) for p in coords],
                              certainty=Certainty.DERIVED, attributes=attrs)
        except Exception as exc:
            attrs["flatten_error"] = str(exc)
            return PlanEntity(EntityKind.UNKNOWN, src, certainty=certainty, attributes=attrs)
    if typ == "LEADER":
        coords = [_xyz_to_wcs(entity, p) for p in entity.vertices]
        return PlanEntity(EntityKind.POLYLINE, src, points=[_xy(p, factor) for p in coords],
                          certainty=Certainty.DERIVED, attributes={**attrs, "source_construct": "LEADER"})
    if typ == "SOLID":
        pts = [entity.dxf.get(k) for k in ("vtx0", "vtx1", "vtx2", "vtx3")]
        pts = [p for p in pts if p is not None]
        return PlanEntity(EntityKind.SOLID, src, points=[_xy(_xyz_to_wcs(entity, p), factor) for p in pts],
                          certainty=certainty, attributes=attrs)
    if typ == "HATCH":
        paths: list[list[list[float]]] = []
        try:
            for boundary in entity.paths:
                if hasattr(boundary, "vertices"):
                    paths.append([_xy(p, factor) for p in boundary.vertices])
                elif hasattr(boundary, "edges"):
                    points: list[list[float]] = []
                    for edge in boundary.edges:
                        if hasattr(edge, "start"):
                            points.append(_xy(edge.start, factor))
                        if hasattr(edge, "end"):
                            points.append(_xy(edge.end, factor))
                    if points:
                        paths.append(points)
        except Exception as exc:
            attrs["boundary_read_error"] = str(exc)
        attrs["boundaries"] = paths
        return PlanEntity(EntityKind.HATCH, src, certainty=Certainty.DERIVED, attributes=attrs)
    return PlanEntity(EntityKind.UNKNOWN, src, certainty=certainty,
                      attributes={**attrs, "raw_attributes_preserved": True})


def _unit(doc: Any, assumed_unit: Unit | None, calibration_mm_per_unit: float | None) -> tuple[Unit, float, int]:
    code = int(doc.header.get("$INSUNITS", 0) or 0)
    raw = unit_from_dxf_insunits(code)
    if calibration_mm_per_unit is not None:
        if not math.isfinite(calibration_mm_per_unit) or calibration_mm_per_unit <= 0:
            raise InputUnitError("قيمة calibration_mm_per_unit يجب أن تكون موجبة ومحدودة.")
        return raw, float(calibration_mm_per_unit), code
    unit = assumed_unit or raw
    if unit == Unit.UNITLESS:
        raise InputUnitError(
            "ملف DXF لا يحدد وحدة قياس صالحة. عيّن --assume-unit صراحةً أو عاير الرسم "
            "ببعد مرجعي معلوم؛ لن يفترض المحرك أن الوحدة مم."
        )
    return unit, to_mm(1.0, unit), code


def _read_with_ezdxf(path: Path, *, assumed_unit: Unit | None,
                     calibration_mm_per_unit: float | None,
                     max_entities: int,
                     include_paperspace: bool) -> PlanDocument:
    parse_method = "ezdxf.readfile"
    recovery_audit: list[str] = []
    try:
        doc = ezdxf.readfile(path)
    except Exception as primary_error:
        try:
            doc, auditor = recover.readfile(path)
            parse_method = "ezdxf.recover.readfile"
            recovery_audit = [str(e) for e in getattr(auditor, "errors", [])]
        except Exception as recovery_error:
            raise DxfReadError(
                f"تعذر على ezdxf القراءة العادية والاسترداد: {primary_error}; {recovery_error}"
            ) from recovery_error

    unit, factor, code = _unit(doc, assumed_unit, calibration_mm_per_unit)
    warnings: list[str] = []
    decisions: list[DecisionRecord] = []
    if parse_method != "ezdxf.readfile":
        warnings.append("تم فتح الرسم عبر مسار الاسترداد؛ يلزم مراجعة بنية المصدر قبل الاعتماد.")
        decisions.append(DecisionRecord(
            action="DXF_RECOVERY_PARSE", certainty=Certainty.DERIVED,
            reason="المحلل القياسي رفض الملف؛ تم استخدام ezdxf.recover دون تعديل ملف المصدر.",
            before={"parser": "ezdxf.readfile", "result": "failed"},
            after={"parser": parse_method, "auditor_errors": recovery_audit[:100]},
        ))
    modelspace = doc.modelspace()
    entities: list[PlanEntity] = []
    counts: dict[str, int] = {}
    active_block_stack: list[str] = []

    def walk(entity: Any, *, block_path: list[str], transform_chain: list[dict[str, Any]],
             inherited_layer: str | None, original_entity: Any | None = None,
             depth: int = 0, synthetic_id: str | None = None,
             certainty: Certainty = Certainty.OBSERVED,
             layout_name: str = "Model") -> None:
        if len(entities) >= max_entities:
            if "تم بلوغ حد الكيانات الآمن" not in " ".join(warnings):
                warnings.append(f"تم بلوغ حد الكيانات الآمن {max_entities}.")
            return
        if depth > 32:
            warnings.append("تم إيقاف فرع بلوكات تجاوز عمق التداخل الآمن 32.")
            return
        typ = entity.dxftype()
        handle = synthetic_id or (entity.dxf.handle if entity.dxf.hasattr("handle") else f"virtual-{len(entities)}")
        raw_layer = entity.dxf.layer if entity.dxf.hasattr("layer") else "0"
        layer = inherited_layer if raw_layer == "0" and inherited_layer else str(raw_layer)
        if typ in {"INSERT", "MINSERT"}:
            block_name = str(entity.dxf.name)
            if block_name in active_block_stack:
                warnings.append(f"تم اكتشاف دورة تداخل في البلوك {block_name!r} (handle={handle}).")
                return
            insert_instances = list(entity.multi_insert()) if typ == "MINSERT" or (
                int(entity.dxf.get("row_count", 1)) > 1 or int(entity.dxf.get("column_count", 1)) > 1
            ) else [entity]
            for instance_index, instance in enumerate(insert_instances):
                try:
                    matrix = _matrix_list(instance)
                    raw_insert = original_entity or entity
                    try:
                        insert_raw_attrs = _safe_json(raw_insert.dxfattribs())
                    except Exception:
                        insert_raw_attrs = {}
                    instance_info = {
                        "insert_handle": str(handle), "block_name": block_name,
                        "matrix44_row_major": matrix, "instance_index": instance_index,
                        "raw_insert_dxf": insert_raw_attrs,
                        "source_to_mm_scale": factor,
                    }
                    virtual = list(instance.virtual_entities())
                    original_layout = doc.blocks.get(block_name)
                    original_children = list(original_layout) if original_layout is not None else []
                    if not virtual:
                        warnings.append(f"البلوك {block_name!r} فارغ أو لم ينتج كيانات افتراضية.")
                    active_block_stack.append(block_name)
                    try:
                        for child_index, child in enumerate(virtual):
                            original_child = original_children[child_index] if child_index < len(original_children) else None
                            child_id = f"{handle}/{block_name}[{instance_index}]/{child_index}"
                            walk(child, block_path=block_path + [block_name],
                                 transform_chain=transform_chain + [instance_info],
                                 inherited_layer=layer, original_entity=original_child,
                                 depth=depth + 1, synthetic_id=child_id,
                                 certainty=Certainty.DERIVED, layout_name=layout_name)
                        for attrib_index, attrib in enumerate(getattr(instance, "attribs", [])):
                            walk(attrib, block_path=block_path + [block_name, "ATTRIB"],
                                 transform_chain=transform_chain + [instance_info],
                                 inherited_layer=layer, depth=depth + 1,
                                 synthetic_id=f"{handle}/{block_name}[{instance_index}]/ATTRIB:{attrib_index}",
                                 certainty=Certainty.DERIVED, layout_name=layout_name)
                    finally:
                        active_block_stack.pop()
                    decisions.append(DecisionRecord(
                        action="BLOCK_INSERT_EXPANSION", certainty=Certainty.DERIVED,
                        reason="فك INSERT إلى كيانات افتراضية مع حفظ مصفوفة التحويل ومسار البلوك.",
                        before={"insert_handle": str(handle), "block_name": block_name,
                                "instance_index": instance_index},
                        after={"expanded_entity_count": len(virtual), "layer_inherited_from_insert": layer},
                    ))
                except Exception as exc:
                    warnings.append(f"تعذر فك البلوك {block_name!r} (handle={handle}): {exc}")
            return
        if typ == "DIMENSION":
            dim_item = _as_plan_entity(
                entity, path, factor, entity_id=str(handle), layer=layer,
                block_path=block_path, transform_chain=transform_chain,
                original_entity=original_entity, certainty=Certainty.DERIVED,
                layout_name=layout_name,
            )
            if dim_item is not None:
                entities.append(dim_item)
                counts["DIMENSION"] = counts.get("DIMENSION", 0) + 1
            try:
                virtual = list(entity.virtual_entities())
                if not virtual:
                    entity.render()
                    virtual = list(entity.virtual_entities())
                for child_index, child in enumerate(virtual):
                    walk(child, block_path=block_path + [f"DIMENSION:{handle}"],
                         transform_chain=transform_chain + [{"dimension_handle": str(handle),
                                                              "rendered": True}],
                         inherited_layer=layer, depth=depth + 1,
                         synthetic_id=f"{handle}/DIM/{child_index}",
                         certainty=Certainty.DERIVED, layout_name=layout_name)
                if virtual:
                    decisions.append(DecisionRecord(
                        action="DIMENSION_GRAPHICS_EXPANSION", certainty=Certainty.DERIVED,
                        reason="استخراج رسومات كيان DIMENSION مع الاحتفاظ بقيمة القياس كتعليق مستقل.",
                        before={"dimension_handle": str(handle), "dimension_text": dim_item.text},
                        after={"graphic_entity_count": len(virtual)},
                    ))
            except Exception as exc:
                warnings.append(f"تم الاحتفاظ ببيانات DIMENSION لكن تعذر استخراج رسوماته (handle={handle}): {exc}")
            return
        item = _as_plan_entity(
            entity, path, factor, entity_id=str(handle), layer=layer,
            block_path=block_path, transform_chain=transform_chain,
            original_entity=original_entity, certainty=certainty, layout_name=layout_name,
        )
        if item is None:
            return
        entities.append(item)
        counts[typ] = counts.get(typ, 0) + 1
        if item.kind == EntityKind.UNKNOWN:
            warnings.append(f"تم حفظ كيان {typ} ككيان UNKNOWN مع بياناته الخام؛ لم يتم إسقاطه بصمت (handle={handle}).")
        if typ == "HATCH":
            warnings.append(f"تم الاحتفاظ بحدود HATCH المتاحة؛ التهشير المعقد/الأقواس لم تُحوّل إلى Solid (handle={handle}).")
        if typ == "LWPOLYLINE" and any(abs(float(value)) > 1e-12 for value in item.attributes.get("bulges", [])):
            decisions.append(DecisionRecord(
                action="BULGE_CURVE_TESSELLATION", certainty=Certainty.DERIVED,
                reason="تم تحويل bulge arcs إلى نقاط معاينة بحد خطأ وتر معلن؛ قيم bulge الأصلية محفوظة.",
                before={"entity_id": str(handle), "raw_bulges": item.attributes.get("bulges", [])},
                after={"sample_point_count": len(item.points), "max_sagitta_mm": 0.5},
            ))
        if typ in {"SPLINE", "ELLIPSE"}:
            warnings.append(f"تم تقريب {typ} إلى نقاط معاينة؛ منحنى DXF الأصلي محفوظ في raw_dxf.")
            decisions.append(DecisionRecord(
                action="CURVE_TESSELLATION", certainty=Certainty.DERIVED,
                reason="تقريب منحنى غير خطي لنقاط معاينة دون تعديل بيانات المصدر.",
                before={"entity_id": str(handle), "dxf_type": typ,
                        "raw_dxf": item.source.raw_dxf},
                after={"sample_point_count": len(item.points), "flattening_tolerance_mm": 0.5},
            ))

    layouts = [modelspace]
    if include_paperspace:
        layouts.extend(layout for layout in doc.layouts if layout.name.lower() != "model")
    for layout in layouts:
        for index, entity in enumerate(layout):
            walk(entity, block_path=[], transform_chain=[], inherited_layer=None,
                 synthetic_id=entity.dxf.handle if entity.dxf.hasattr("handle") else f"{layout.name}-{index}",
                 layout_name=layout.name)
            if len(entities) >= max_entities:
                break
        if len(entities) >= max_entities:
            break

    if not entities:
        warnings.append("لم ينتج القارئ أي كيان هندسي. تحقق من XREFs أو الكيانات المخفية أو تلف الرسم.")
    return PlanDocument(
        source_file=str(path), source_format="dxf", source_unit=unit,
        entities=entities, warnings=warnings,
        metadata={
            "dxf_insunits": code, "parse_method": parse_method,
            "entity_count_modelspace": len(modelspace), "expanded_entity_count": len(entities),
            "include_paperspace": include_paperspace,
            "entity_type_counts": counts, "recovery_audit": recovery_audit,
            "scale_to_mm": factor,
            "unit_source": "calibration_mm_per_unit" if calibration_mm_per_unit else (
                "explicit_assumption" if assumed_unit else "$INSUNITS"),
            "raw_coordinate_policy": "raw DXF attributes + block path + transform matrices retained per entity",
            "normalization": "supported geometry coordinates converted to millimetres; no snapping or silent healing",
        }, decisions=decisions,
    )


def _raw_entity_to_plan(record: dict[str, Any], path: Path, factor: float) -> PlanEntity | None:
    raw: RawRecord = record["raw_entity"]
    typ = raw.kind
    transform = tuple(record["transform"])

    def p(code_x: int, code_y: int) -> list[float]:
        q = (raw.number(code_x), raw.number(code_y))
        x, y = (transform[0] * q[0] + transform[2] * q[1] + transform[4],
                transform[1] * q[0] + transform[3] * q[1] + transform[5])
        return [x * factor, y * factor]

    src = SourceRef(
        file=source_name(path), entity_id=raw.first(5, "") or None,
        layer=str(record.get("layer", raw.first(8, "0"))), original_entity_type=typ,
        block_path=list(record.get("block_path", [])),
        transform_chain=list(record.get("transform_chain", [])) + (
            [{"raw_affine_2d": list(transform)}] if record.get("block_path") else []
        ),
        raw_dxf=raw.json(),
    )
    attrs = {"dxf_type": typ, "raw_group_codes": raw.json()["groups"], "salvage_parser": True}
    certainty = Certainty.DERIVED if record.get("block_path") else Certainty.OBSERVED
    if typ == "LINE":
        return PlanEntity(EntityKind.LINE, src, points=[p(10, 20), p(11, 21)],
                          certainty=Certainty.DERIVED if record.get("block_path") else Certainty.OBSERVED,
                          attributes=attrs)
    if typ == "LWPOLYLINE":
        xs = raw.all(10); ys = raw.all(20)
        points = []
        for x, y in zip(xs, ys):
            xx, yy = (transform[0] * float(x) + transform[2] * float(y) + transform[4],
                      transform[1] * float(x) + transform[3] * float(y) + transform[5])
            points.append([xx * factor, yy * factor])
        attrs["closed"] = bool(int(raw.number(70, 0)) & 1)
        attrs["bulges"] = [float(v) for v in raw.all(42)]
        return PlanEntity(EntityKind.POLYLINE, src, points=points,
                          certainty=Certainty.DERIVED if record.get("block_path") else Certainty.OBSERVED,
                          attributes=attrs)
    if typ in {"CIRCLE", "ARC"}:
        return PlanEntity(EntityKind.CIRCLE if typ == "CIRCLE" else EntityKind.ARC,
                          src, center=p(10, 20), radius=raw.number(40) * factor,
                          start_angle_deg=raw.number(50) if typ == "ARC" else None,
                          end_angle_deg=raw.number(51) if typ == "ARC" else None,
                          certainty=Certainty.DERIVED if record.get("block_path") else Certainty.OBSERVED,
                          attributes=attrs)
    if typ == "POINT":
        return PlanEntity(EntityKind.POINT, src, points=[p(10, 20)], certainty=certainty, attributes=attrs)
    if typ in {"TEXT", "MTEXT"}:
        return PlanEntity(EntityKind.TEXT, src, points=[p(10, 20)],
                          text="".join(raw.all(1) + raw.all(3)), certainty=certainty, attributes=attrs)
    if typ == "DIMENSION":
        points = []
        for xcode, ycode in ((10, 20), (13, 23), (14, 24), (15, 25), (16, 26)):
            if raw.all(xcode) and raw.all(ycode):
                points.append(p(xcode, ycode))
        attrs.update({"dimension_type": int(raw.number(70, 0)),
                      "measurement_raw": raw.number(42, 0.0),
                      "measurement_mm": raw.number(42, 0.0) * factor,
                      "dimension_text": raw.first(1, "")})
        return PlanEntity(EntityKind.DIMENSION, src, points=points,
                          text=raw.first(1, ""), certainty=Certainty.DERIVED, attributes=attrs)
    if typ == "SOLID":
        points = []
        for xcode, ycode in ((10, 20), (11, 21), (12, 22), (13, 23)):
            if raw.all(xcode) and raw.all(ycode):
                points.append(p(xcode, ycode))
        return PlanEntity(EntityKind.SOLID, src, points=points, certainty=certainty, attributes=attrs)
    return PlanEntity(EntityKind.UNKNOWN, src, certainty=certainty,
                      attributes={**attrs, "raw_entity_preserved": True})


def _read_raw_salvage(path: Path, *, assumed_unit: Unit | None,
                      calibration_mm_per_unit: float | None,
                      max_entities: int, primary_error: str,
                      recovery_error: str) -> PlanDocument:
    raw = parse_ascii_dxf(path)
    code = int(float(raw.header.get("$INSUNITS", "0") or 0))
    raw_unit = unit_from_dxf_insunits(code)
    if calibration_mm_per_unit is not None:
        if not math.isfinite(calibration_mm_per_unit) or calibration_mm_per_unit <= 0:
            raise InputUnitError("قيمة calibration_mm_per_unit يجب أن تكون موجبة ومحدودة.")
        unit, factor = raw_unit, float(calibration_mm_per_unit)
        unit_source = "calibration_mm_per_unit"
    else:
        unit = assumed_unit or raw_unit
        if unit == Unit.UNITLESS:
            raise InputUnitError(
                "ملف DXF لا يحدد وحدة قياس صالحة. تم إيقاف مسار الإنقاذ أيضًا؛ "
                "صرّح بالوحدة أو قدم معايرة مرجعية صريحة."
            )
        factor = to_mm(1.0, unit)
        unit_source = "explicit_assumption" if assumed_unit else "$INSUNITS"
    expanded, warnings, salvage_decisions = expand_raw_records(raw, max_entities=max_entities)
    entities: list[PlanEntity] = []
    type_counts: dict[str, int] = {}
    for item in expanded:
        entity = _raw_entity_to_plan(item, path, factor)
        if entity is None:
            continue
        entities.append(entity)
        key = entity.source.original_entity_type or "UNKNOWN"
        type_counts[key] = type_counts.get(key, 0) + 1
    if not entities:
        raise DxfReadError(
            "فشل ezdxf والمحلل الاحتياطي لم يجد كيانات هندسية قابلة للإنقاذ. "
            f"ezdxf={primary_error}; recover={recovery_error}; salvage_warnings={warnings[:10]}"
        )
    warning = (
        "تم استخدام قارئ ASCII salvage بعد فشل ezdxf القياسي والاسترداد. "
        "النتيجة للمراجعة فقط؛ قد لا تغطي كل أنواع DXF أو خصائص الكيانات المتقدمة."
    )
    warnings.insert(0, warning)
    decisions = [DecisionRecord(
        action="ASCII_DXF_SALVAGE", certainty=Certainty.DERIVED,
        reason="تم استخراج أزواج group-code وكيانات ENTITIES/BLOCKS دون تعديل ملف المصدر.",
        before={"ezdxf_error": primary_error, "recover_error": recovery_error},
        after={"expanded_entity_count": len(entities), "encoding": raw.encoding,
               "block_count": len(raw.blocks)},
    )]
    decisions.extend(DecisionRecord(
        action=str(item.get("action", "RAW_DXF_TRANSFORM")), certainty=Certainty.DERIVED,
        reason=str(item.get("reason", "عملية توسيع هندسية في قارئ الإنقاذ.")),
        before=item.get("before", {}), after=item.get("after", {}),
    ) for item in salvage_decisions)
    return PlanDocument(
        source_file=str(path), source_format="dxf", source_unit=unit,
        entities=entities, warnings=warnings,
        metadata={
            "dxf_insunits": code, "parse_method": "continuum_ascii_salvage",
            "encoding": raw.encoding, "block_count": len(raw.blocks),
            "expanded_entity_count": len(entities), "entity_type_counts": type_counts,
            "scale_to_mm": factor, "unit_source": unit_source,
            "raw_coordinate_policy": "all available raw group codes and affine block transforms retained",
            "normalization": "2D coordinates normalized to millimetres; no snapping or silent healing",
        }, decisions=decisions,
    )


def read_dxf(path: str | Path, *, assumed_unit: Unit | None = None,
             calibration_mm_per_unit: float | None = None,
             max_entities: int = 200_000,
             include_paperspace: bool = False) -> PlanDocument:
    """Read DXF with fast parse -> ezdxf recovery -> conservative ASCII salvage.

    INSERT/MINSERT blocks are expanded recursively. DIMENSION metadata and rendered graphics are
    retained. Unknown entities are preserved as UNKNOWN rather than silently discarded.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if max_entities <= 0:
        raise ValueError("max_entities يجب أن يكون أكبر من صفر.")
    try:
        return _read_with_ezdxf(
            path, assumed_unit=assumed_unit,
            calibration_mm_per_unit=calibration_mm_per_unit,
            max_entities=max_entities, include_paperspace=include_paperspace,
        )
    except InputUnitError:
        raise
    except Exception as exc:
        first_error = exc if isinstance(exc, DxfReadError) else DxfReadError(
            f"تعطل مسار ezdxf بأمان: {type(exc).__name__}: {exc}"
        )
        try:
            return _read_raw_salvage(
                path, assumed_unit=assumed_unit,
                calibration_mm_per_unit=calibration_mm_per_unit,
                max_entities=max_entities, primary_error=str(first_error),
                recovery_error="embedded in primary ezdxf recovery failure",
            )
        except InputUnitError:
            raise
        except Exception as salvage_error:
            raise DxfReadError(
                f"تعذر قراءة DXF بعد جميع المسارات. {first_error}. مسار الإنقاذ: {salvage_error}"
            ) from salvage_error
