from __future__ import annotations

import json
from pathlib import Path
from .models import QAReport


def write_report(report: QAReport, base_path: str | Path) -> tuple[Path, Path]:
    base = Path(base_path); base.parent.mkdir(parents=True, exist_ok=True)
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# تقرير فحص Continuum", "", f"**الحالة:** `{report.status}`", "",
             f"- أخطاء: {report.error_count}", f"- تحذيرات: {report.warning_count}", "",
             "## المقاييس", "", "```json",
             json.dumps(report.metrics, ensure_ascii=False, indent=2), "```", "", "## الملاحظات", ""]
    if not report.issues: lines.append("لا توجد مشكلات ضمن الاختبارات التي تم تنفيذها.")
    for issue in report.issues:
        lines += [f"### [{issue.severity.upper()}] {issue.code}", issue.message]
        if issue.element_id: lines.append(f"العنصر: `{issue.element_id}`")
        if issue.recommendation: lines.append(f"التوصية: {issue.recommendation}")
        lines.append("")
    lines += ["## حدود الفحص", ""] + [f"- {x}" for x in report.limitations]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path
