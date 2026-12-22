from __future__ import annotations

from .models import AcceptanceStatus, PlanDocument, QAReport, QAIssue, Unit


def validate_import(document: PlanDocument) -> QAReport:
    issues: list[QAIssue] = []
    if document.source_unit == Unit.UNITLESS and document.metadata.get("unit_source") != "calibration_mm_per_unit":
        issues.append(QAIssue("UNKNOWN_SOURCE_UNIT", "error",
                              "وحدة المصدر غير محددة؛ لا يمكن إصدار إحداثيات mm موثوقة دون معايرة صريحة."))
    if not document.entities:
        issues.append(QAIssue("EMPTY_IMPORT", "error", "القارئ لم يستخرج أي كيان هندسي."))
    method = str(document.metadata.get("parse_method", "unknown"))
    if method in {"ezdxf.recover.readfile", "continuum_ascii_salvage"}:
        issues.append(QAIssue("NON_STANDARD_PARSE_PATH", "warning",
                              "تم استخدام مسار استرداد؛ يلزم فحص المصدر قبل الاعتماد.",
                              evidence={"parse_method": method}))
    for warning in document.warnings:
        # Reader diagnostics are preserved as warnings rather than silently repaired.
        issues.append(QAIssue("IMPORT_DIAGNOSTIC", "warning", warning))
    if any(i.severity == "error" for i in issues):
        status = AcceptanceStatus.REJECTED.value
    elif issues:
        status = AcceptanceStatus.REVIEW_REQUIRED.value
    else:
        status = AcceptanceStatus.STRUCTURE_VALID.value
    return QAReport(
        status=status, issues=issues,
        metrics={
            "entity_count": len(document.entities),
            "source_unit": document.source_unit.value,
            "normalized_unit": document.normalized_unit.value,
            "parse_method": method,
            "decision_count": len(document.decisions),
            "block_expansions": sum(d.action == "BLOCK_INSERT_EXPANSION" for d in document.decisions),
            "dimension_expansions": sum(d.action == "DIMENSION_GRAPHICS_EXPANSION" for d in document.decisions),
        },
        limitations=[
            "STRUCTURE_VALID لا تعني مطابقة هندسية للمصدر؛ يلزم Geometry Fidelity بمقارنة مرجعية مستقلة.",
            "لا ينفذ الاستيراد أي Snap أو healing أو تعديل صامت على المصدر.",
        ],
        acceptance_basis=[
            "تم التصريح بالوحدة أو معايرتها قبل تحويل الإحداثيات إلى mm.",
            "تم الاحتفاظ بمعرفات المصدر وطبقات DXF والبلوكات وسلاسل التحويل المتاحة.",
            "أي استرداد أو تقريب منحنيات أو كيان غير معروف يظهر كتحذير ويمنع الاعتماد التلقائي.",
        ],
    )
