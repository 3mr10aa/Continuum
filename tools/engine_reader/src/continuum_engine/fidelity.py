from __future__ import annotations

from typing import Any
import math

from shapely.geometry import GeometryCollection, LineString, MultiLineString, Polygon, box

from .models import QAIssue


def _geometry_for_element(element: dict[str, Any]):
    """Build a 2D comparison geometry from explicit, already-normalized millimetre data."""
    kind = element.get("type")
    if element.get("polygon"):
        try:
            return Polygon(element["polygon"])
        except Exception:
            return None
    if kind in {"wall", "door", "window"} and element.get("axis"):
        try:
            return LineString(element["axis"])
        except Exception:
            return None
    if kind == "court" and all(k in element for k in ("origin", "width_mm", "length_mm")):
        x, y = element["origin"]
        w, h = float(element["width_mm"]), float(element["length_mm"])
        return box(x, y, x + w, y + h)
    if kind in {"stair", "retractable_seating"} and all(
        k in element for k in ("origin", "width_mm")
    ):
        depth = element.get("total_run_mm")
        if depth is None:
            rows = int(element.get("rows", 0) or 0)
            row_depth = float(element.get("row_depth_mm", 0.0) or 0.0)
            depth = rows * row_depth if rows > 0 and row_depth > 0 else None
        if depth is not None and float(depth) > 0:
            x, y = element["origin"]
            return box(x, y, x + float(element["width_mm"]), y + float(depth))
    return None


def _valid_geometry(geom: Any) -> bool:
    return geom is not None and not geom.is_empty and bool(getattr(geom, "is_valid", True))


def _corridor_widths(reference: dict[str, Any], model: dict[str, Any], project: dict[str, Any]):
    """Return separately declared reference/model corridor widths; never copy one side silently."""
    project_width = project.get("fidelity_line_corridor_mm")

    def pick(element: dict[str, Any]) -> float | None:
        for key in ("thickness_mm", "width_mm", "fidelity_corridor_mm", "comparison_corridor_mm"):
            try:
                value = float(element.get(key))
                if math.isfinite(value) and value > 0:
                    return value
            except (TypeError, ValueError):
                continue
        try:
            value = float(project_width)
            if math.isfinite(value) and value > 0:
                return value
        except (TypeError, ValueError):
            pass
        return None

    return pick(reference), pick(model)


def _geometry_metrics(reference: Any, model: Any, ref_element: dict[str, Any],
                      model_element: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    hausdorff = float(reference.hausdorff_distance(model))
    ref_length, model_length = float(reference.length), float(model.length)
    ref_area, model_area = float(reference.area), float(model.area)
    result: dict[str, Any] = {
        "geometry_type": reference.geom_type,
        "hausdorff_distance_mm": hausdorff,
        "reference_length_mm": ref_length,
        "model_length_mm": model_length,
        "length_delta_mm": abs(ref_length - model_length),
        "reference_area_mm2": ref_area if ref_area > 0 else None,
        "model_area_mm2": model_area if model_area > 0 else None,
        "area_delta_mm2": abs(ref_area - model_area) if ref_area > 0 or model_area > 0 else None,
        "area_delta_percent": (
            abs(ref_area - model_area) / max(ref_area, 1e-12) * 100.0 if ref_area > 0 else None
        ),
        "intersection_over_union": None,
        "iou_basis": None,
    }
    if ref_area > 0 or model_area > 0:
        union = float(reference.union(model).area)
        inter = float(reference.intersection(model).area)
        result["intersection_over_union"] = inter / union if union > 0 else 1.0
        result["iou_basis"] = "native_area_geometry"
    else:
        reference_width, model_width = _corridor_widths(ref_element, model_element, project)
        if reference_width and model_width:
            ref_corridor = reference.buffer(reference_width / 2.0, cap_style="round", join_style="round")
            model_corridor = model.buffer(model_width / 2.0, cap_style="round", join_style="round")
            union = float(ref_corridor.union(model_corridor).area)
            inter = float(ref_corridor.intersection(model_corridor).area)
            corridor_delta = abs(float(ref_corridor.area - model_corridor.area))
            result["intersection_over_union"] = inter / union if union > 0 else 1.0
            result["iou_basis"] = "buffered_centerline"
            result["reference_corridor_width_mm"] = reference_width
            result["model_corridor_width_mm"] = model_width
            result["corridor_area_delta_mm2"] = corridor_delta
            result["reference_area_mm2"] = float(ref_corridor.area)
            result["model_area_mm2"] = float(model_corridor.area)
            result["area_delta_mm2"] = corridor_delta
            result["area_delta_percent"] = corridor_delta / max(float(ref_corridor.area), 1e-12) * 100.0
        else:
            result["iou_unavailable_reason"] = (
                "العنصر الخطي يفتقد عرض مقارنة صريحًا في المرجع أو النموذج؛ لم يُخترع عرض لحساب IoU أو فرق المساحة."
            )
    return result


def compare_project_geometry(project: dict[str, Any]) -> tuple[list[QAIssue], dict[str, Any]]:
    """Per-element geometric fidelity report in mm, without auto-repair or auto-approval."""
    reference = project.get("reference_geometry")
    if not reference:
        return [], {"enabled": False, "reason": "no independent reference_geometry supplied"}

    expected = {str(e.get("id")): e for e in reference.get("elements", [])}
    actual = {str(e.get("id")): e for e in project.get("elements", [])}
    tolerances = {
        "hausdorff_mm": project.get("fidelity_tolerance_mm"),
        "length_delta_mm": project.get("fidelity_length_tolerance_mm"),
        "area_delta_mm2": project.get("fidelity_area_tolerance_mm2"),
        "iou_min": project.get("fidelity_iou_min"),
    }
    issues: list[QAIssue] = []
    metrics: dict[str, Any] = {
        "enabled": True, "units": "mm", "tolerances": tolerances,
        "comparison_policy": "read-only; no snapping, healing, or automatic approval",
        "elements": {},
    }

    for element_id, ref_element in expected.items():
        model_element = actual.get(element_id)
        if model_element is None:
            issues.append(QAIssue(
                "REFERENCE_ELEMENT_MISSING", "error",
                "العنصر المرجعي غير موجود في النموذج المعاد بناؤه.", element_id,
            ))
            continue
        rg = _geometry_for_element(ref_element)
        mg = _geometry_for_element(model_element)
        if not _valid_geometry(rg) or not _valid_geometry(mg):
            metrics["elements"][element_id] = {
                "hausdorff_distance_mm": None, "length_delta_mm": None,
                "area_delta_mm2": None, "intersection_over_union": None,
                "comparison_status": "INCOMPARABLE",
            }
            issues.append(QAIssue(
                "REFERENCE_GEOMETRY_INCOMPARABLE", "warning",
                "تعذر إنشاء هندسة صالحة للمقارنة؛ لم يتم افتراض أو إصلاح الشكل.", element_id,
            ))
            continue
        try:
            item = _geometry_metrics(rg, mg, ref_element, model_element, project)
        except Exception as exc:
            issues.append(QAIssue("FIDELITY_COMPUTE_FAILED", "error",
                                  f"فشل حساب Fidelity: {exc}", element_id))
            continue
        item["comparison_status"] = "MEASURED"
        metrics["elements"][element_id] = item
        checks = [
            ("hausdorff_distance_mm", tolerances["hausdorff_mm"], "GEOMETRIC_DEVIATION_EXCEEDED"),
            ("length_delta_mm", tolerances["length_delta_mm"], "LENGTH_TOLERANCE_EXCEEDED"),
            ("area_delta_mm2", tolerances["area_delta_mm2"], "AREA_TOLERANCE_EXCEEDED"),
        ]
        for metric_key, threshold, code in checks:
            if threshold is not None and item.get(metric_key) is not None and float(item[metric_key]) > float(threshold):
                issues.append(QAIssue(
                    code, "error", f"{metric_key} تجاوز الحد المسموح.", element_id,
                    evidence={"measured": item[metric_key], "threshold": threshold},
                    recommendation="راجع المصدر والمعايرة يدويًا؛ لا تنفذ Snap أو تصحيحًا تلقائيًا.",
                ))
        if tolerances["iou_min"] is not None and item["intersection_over_union"] is not None:
            if float(item["intersection_over_union"]) < float(tolerances["iou_min"]):
                issues.append(QAIssue(
                    "IOU_BELOW_MINIMUM", "error", "نسبة التداخل IoU أقل من الحد المطلوب.", element_id,
                    evidence={"measured": item["intersection_over_union"],
                              "threshold": tolerances["iou_min"], "basis": item["iou_basis"]},
                ))

    missing_from_reference = sorted(set(actual) - set(expected))
    metrics["model_elements_without_reference"] = missing_from_reference
    if missing_from_reference:
        issues.append(QAIssue(
            "ELEMENTS_WITHOUT_REFERENCE", "warning",
            "توجد عناصر في النموذج بلا هندسة مرجعية مستقلة.",
            evidence={"element_ids": missing_from_reference},
        ))
    if not any(v.get("comparison_status") == "MEASURED" for v in metrics["elements"].values()):
        issues.append(QAIssue("NO_COMPARABLE_ELEMENTS", "warning",
                              "لم يتم قياس أي عنصر قابل للمقارنة هندسيًا."))
    unset = [key for key, value in tolerances.items() if value is None]
    if unset:
        issues.append(QAIssue(
            "FIDELITY_LIMITS_PARTIAL", "warning",
            "تم حساب المؤشرات المتاحة دون بعض حدود القبول؛ لا يصدر حكم مطابقة نهائي.",
            evidence={"unset_limits": unset},
        ))
    metrics["compared_count"] = sum(
        v.get("comparison_status") == "MEASURED" for v in metrics["elements"].values()
    )
    metrics["uncompared_count"] = len(metrics["elements"]) - metrics["compared_count"]
    return issues, metrics
