from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from shapely import Polygon

from .models import QAIssue, QAReport
from .fidelity import compare_project_geometry
from .models import AcceptanceStatus


REQUIRED = {
    "wall": ["axis", "thickness_mm", "height_mm"],
    "floor": ["polygon"], "stage": ["polygon"],
    "stair": ["origin", "width_mm", "total_run_mm", "total_rise_mm", "steps"],
    "retractable_seating": ["origin", "width_mm", "row_depth_mm", "row_rise_mm", "rows"],
    "court": ["origin", "width_mm", "length_mm"],
    "wall_bars": ["origin", "width_mm", "rungs", "spacing_mm"],
    "door": ["axis", "height_mm"], "window": ["axis", "height_mm"],
    "equipment": ["footprint", "height_mm"],
}


def validate_project(project: dict[str, Any]) -> QAReport:
    issues: list[QAIssue] = []
    if project.get("units") != "mm":
        issues.append(QAIssue("UNIT_NOT_NORMALIZED", "error",
                              "المشروع يجب أن يستخدم mm كوحدة داخلية موحدة."))
    elements = project.get("elements")
    if not isinstance(elements, list) or not elements:
        issues.append(QAIssue("NO_ELEMENTS", "error", "لا توجد عناصر هندسية في المشروع."))
        elements = []
    seen: set[str] = set()
    for i, el in enumerate(elements):
        if not isinstance(el, dict):
            issues.append(QAIssue("INVALID_ELEMENT_RECORD", "error",
                                  "كل عنصر يجب أن يكون كائنًا هندسيًا منظمًا.",
                                  evidence={"element_index": i}))
            continue
        eid = str(el.get("id", f"element-{i}"))
        if eid in seen:
            issues.append(QAIssue("DUPLICATE_ELEMENT_ID", "error", "معرّف العنصر مكرر.", eid))
        seen.add(eid)
        typ = el.get("type", "unknown")
        certainty = el.get("certainty")
        allowed_certainty = {"observed", "derived", "inferred", "assumed", "approved"}
        if certainty not in allowed_certainty:
            issues.append(QAIssue("CERTAINTY_UNSPECIFIED", "warning",
                                  "درجة اليقين غير محددة صراحةً؛ لا يجوز اعتبار العنصر معتمدًا.", eid))
        if certainty == "approved" and not all(el.get(k) for k in ("approval_id", "approved_by", "approval_note")):
            issues.append(QAIssue("APPROVAL_PROVENANCE_MISSING", "error",
                                  "لا يمكن تعيين approved دون سجل اعتماد بشري صريح.", eid))
        if typ not in REQUIRED:
            issues.append(QAIssue("UNSUPPORTED_OR_UNKNOWN_TYPE", "error",
                                  f"نوع العنصر غير مدعوم أو غير معروف: {typ}.", eid))
            continue
        for key in REQUIRED[typ]:
            if key not in el or el[key] is None:
                issues.append(QAIssue("MISSING_REQUIRED_PARAMETER", "error",
                                      f"المعامل الإلزامي مفقود: {key}.", eid,
                                      recommendation="لا تستنتج القيمة تلقائيًا؛ أدخلها من مستند موثوق أو اعتمدها بشريًا."))
        if typ in {"floor", "stage"} and el.get("polygon"):
            try:
                poly = Polygon(el["polygon"])
                if not poly.is_valid or poly.area <= 0:
                    issues.append(QAIssue("INVALID_FOOTPRINT", "error", "حدود المسطح غير صالحة هندسيًا.", eid,
                                          evidence={"valid": poly.is_valid, "area": poly.area}))
            except Exception as exc:
                issues.append(QAIssue("INVALID_FOOTPRINT_DATA", "error",
                                      f"تعذر تفسير إحداثيات المسطح: {exc}", eid))
        if typ == "wall" and all(k in el for k in ("axis", "thickness_mm", "height_mm")):
            try:
                if float(el["thickness_mm"]) <= 0 or float(el["height_mm"]) <= 0:
                    issues.append(QAIssue("NON_POSITIVE_WALL_DIMENSION", "error",
                                          "سماكة الحائط وارتفاعه يجب أن يكونا أكبر من صفر.", eid))
            except (TypeError, ValueError):
                issues.append(QAIssue("INVALID_WALL_DIMENSION", "error",
                                      "سماكة الحائط أو ارتفاعه ليست قيمة رقمية.", eid))
    fidelity_issues, fidelity_metrics = compare_project_geometry(project)
    issues.extend(fidelity_issues)
    decision_log = project.get("decision_log", [])
    if not isinstance(decision_log, list):
        issues.append(QAIssue("INVALID_DECISION_LOG", "error", "decision_log يجب أن يكون قائمة."))
        decision_log = []
    for decision_index, decision in enumerate(decision_log):
        if not isinstance(decision, dict):
            issues.append(QAIssue("INVALID_DECISION_RECORD", "error",
                                  "سجل القرار يجب أن يكون كائنًا منظمًا.",
                                  evidence={"decision_index": decision_index}))
            continue
        if decision.get("certainty") == "approved" and not all(
            decision.get(k) for k in ("decision_id", "approved_by", "approval_note")
        ):
            issues.append(QAIssue("APPROVAL_PROVENANCE_MISSING", "error",
                                  "سجل القرار approved يفتقد بيانات الاعتماد البشري.",
                                  evidence={"decision_index": decision_index}))
    unresolved = project.get("unresolved", [])
    if not isinstance(unresolved, list):
        issues.append(QAIssue("INVALID_UNRESOLVED_LIST", "error", "unresolved يجب أن تكون قائمة."))
        unresolved = []
    for item in unresolved:
        if not isinstance(item, dict):
            issues.append(QAIssue("INVALID_UNRESOLVED_RECORD", "error",
                                  "عنصر unresolved يجب أن يكون كائنًا."))
            continue
        issues.append(QAIssue("UNRESOLVED_INPUT", "warning",
                              f"قيمة هندسية غير محسومة: {item.get('parameter','unknown')}.",
                              item.get("element_id"), item,
                              recommendation="أرفق قياسًا أو تفصيلة أو اعتمادًا بشريًا قبل التوليد النهائي."))
    status = AcceptanceStatus.REJECTED.value if any(i.severity == "error" for i in issues) else (
        AcceptanceStatus.REVIEW_REQUIRED.value if issues else AcceptanceStatus.STRUCTURE_VALID.value)
    return QAReport(status=status, issues=issues,
                    metrics={"element_count": len(elements), "unresolved_count": len(unresolved),
                             "fidelity": fidelity_metrics},
                    limitations=[
                        "STRUCTURE_VALID لا تعني المطابقة مع المصدر؛ تعني فقط اجتياز فحوصات البنية والمعاملات الحالية.",
                        "GEOMETRY_CHECKS_PASSED لا تعني وحدها تطابق التصميم أو صلاحية إنشائية أو اعتمادًا بشريًا.",
                    ],
                    acceptance_basis=[
                        "لا يتم تحويل inferred أو assumed إلى approved تلقائيًا.",
                        "لا يتم تنفيذ snapping أو إصلاح هندسي صامت؛ كل تغيير يجب أن يظهر في سجل قرار.",
                        "يجب توفير مرجع مستقل وحدود قبول صريحة لإصدار حكم Fidelity.",
                    ])


def validate_scene(scene: trimesh.Scene) -> QAReport:
    issues: list[QAIssue] = []
    meshes = [g for g in scene.geometry.values() if isinstance(g, trimesh.Trimesh)]
    for name, mesh in scene.geometry.items():
        if not isinstance(mesh, trimesh.Trimesh):
            issues.append(QAIssue("NON_MESH_GEOMETRY", "warning", "العنصر ليس شبكة مثلثية.", str(name)))
            continue
        if len(mesh.faces) == 0 or len(mesh.vertices) == 0:
            issues.append(QAIssue("EMPTY_MESH", "error", "المجسم بلا رؤوس أو أوجه.", str(name)))
        if not mesh.is_watertight:
            issues.append(QAIssue("NON_WATERTIGHT_MESH", "error", "المجسم ليس مغلقًا (watertight).", str(name)))
        if not np.isfinite(mesh.vertices).all():
            issues.append(QAIssue("NON_FINITE_COORDINATES", "error", "إحداثيات NaN أو Infinity.", str(name)))
        if mesh.volume < -1e-6:
            issues.append(QAIssue("NEGATIVE_VOLUME", "warning", "اتجاه الأوجه قد يكون معكوسًا.", str(name)))
    if not meshes:
        issues.append(QAIssue("EMPTY_SCENE", "error", "لم يتم إنشاء أي مجسمات ثلاثية الأبعاد."))
    bounds = scene.bounds.tolist() if meshes and scene.bounds is not None else None
    status = "REJECTED" if any(i.severity == "error" for i in issues) else (
        "REVIEW_REQUIRED" if issues else "GEOMETRY_CHECKS_PASSED")
    return QAReport(status, issues, {"mesh_count": len(meshes), "bounds_mm": bounds,
                                     "watertight_meshes": sum(m.is_watertight for m in meshes),
                                     "total_volume_mm3": float(sum(abs(m.volume) for m in meshes))},
                    ["اختبار watertight لا يثبت صحة التصميم أو مطابقته للمخطط.",
                     "لم يتم في هذا الإصدار إجراء تحليل إنشائي أو اشتراطات كود أو تحليل إخلاء."])
