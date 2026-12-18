# SPDX-License-Identifier: GPL-3.0-or-later
"""The fixed report: same sections, same order, same ids, every run."""
from __future__ import annotations

from .checks import NAMES
from .model import quantities

SEVERITY_AR = {"critical": "حرج", "major": "مهم", "minor": "بسيط"}


def build_report(model: dict, issues: list, previous: dict | None = None, generated_at: str = "") -> dict:
    before = {i["id"]: i for i in (previous or {}).get("issues", [])}
    current = []
    for issue in issues:
        status = "مستمرة" if issue["id"] in before else "جديدة"
        current.append({**issue, "status": status})
    now = {i["id"] for i in current}
    resolved = [{k: v for k, v in i.items() if k != "status"} for k, i in before.items() if k not in now]
    counts = {s: sum(i["severity"] == s for i in current) for s in SEVERITY_AR}
    assumed = {}
    for e in model["elements"]:
        for what in e["assumed"]:
            row = assumed.setdefault(e["category"], {})
            row[what] = row.get(what, 0) + 1
    return {"schema": "unified-report/1", "project": model["project"]["name"], "generated_at": generated_at,
            "compared_with_previous": previous is not None, "counts": counts,
            "sources": model["sources"], "issues": current, "resolved": resolved,
            "assumptions": assumed, "unrecognized_layers": model["unrecognized"], "notes": model["notes"],
            "quantities": quantities(model), "element_count": len(model["elements"])}


def _cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def to_markdown(report: dict) -> str:
    out = [f"# تقرير التنسيق: {report['project']}", ""]
    if report["generated_at"]:
        out += [f"تاريخ التشغيل: {report['generated_at']}", ""]
    out += ["> مسودة آلية مبنية على الهندسة المرسومة فقط. مش تصميم إنشائي ولا مراجعة كود، "
            "ولازم مهندس مسؤول يعتمدها.", "", "## 1. اللوحات المقروءة", "",
            "| اللوحة | الملف | التخصص | الدور | العناصر الخام | sha256 |", "|---|---|---|---|---|---|"]
    for s in report["sources"]:
        out.append(f"| {s['id']} | {_cell(s['file'])} | {s['discipline']} | {s['level']} | {s['entities']} "
                   f"| `{s['sha256'][:12]}` |")
    c = report["counts"]
    out += ["", "## 2. الملخص", "",
            f"- عدد العناصر في النموذج: **{report['element_count']}**",
            f"- المشاكل: **{len(report['issues'])}** (حرج {c['critical']}، مهم {c['major']}، بسيط {c['minor']})"]
    if report["compared_with_previous"]:
        fresh = sum(i["status"] == "جديدة" for i in report["issues"])
        out.append(f"- مقارنة بالتقرير السابق: جديدة {fresh}، مستمرة {len(report['issues']) - fresh}، "
                   f"اتحلت {len(report['resolved'])}")
    out += ["", "## 3. المشاكل", ""]
    if not report["issues"]:
        out.append("مفيش مشاكل ظهرت بالقواعد الحالية.")
    else:
        out += ["| الرقم | الخطورة | النوع | المكان | التفاصيل | الحالة | مبني على افتراض؟ |",
                "|---|---|---|---|---|---|---|"]
        for i in report["issues"]:
            place = f"{i['level']}" + (f" محور {i['grid']}" if i["grid"] else "") + \
                f" (x={i['location'][0]}, y={i['location'][1]}, z={i['location'][2]})"
            out.append(f"| {i['id']} | {SEVERITY_AR[i['severity']]} | {i['title']} | {_cell(place)} "
                       f"| {_cell(i['detail'])} | {i['status']} | {'أيوه' if i['depends_on_assumption'] else 'لا'} |")
        out += ["", "### الحل المقترح لكل نوع", ""]
        seen = {}
        for i in report["issues"]:
            seen.setdefault(i["rule"], (i["title"], i["suggestion"]))
        out += [f"- **{title}** (`{rule}`): {suggestion}" for rule, (title, suggestion) in seen.items()]
    out += ["", "## 4. مشاكل اتحلت من التقرير السابق", ""]
    out += [f"- {i['id']}: {i['title']}. {i['detail']}" for i in report["resolved"]] or ["لا يوجد."]
    out += ["", "## 5. الافتراضات", "",
            "اللوحة 2D مفيهاش كل أبعاد المنسوب. دي الحاجات اللي المحول افترضها:", ""]
    words = {"z": "المنسوب", "size": "المقاس", "depth": "العمق", "height": "الارتفاع", "thickness": "السُمك"}
    out += [f"- {NAMES.get(cat, cat)}: " + "، ".join(f"{words.get(k, k)} لعدد {n}" for k, n in row.items())
            for cat, row in report["assumptions"].items()] or ["لا يوجد."]
    out += [f"- اللوحة {s['id']}: الملف مش محدد وحدة الرسم، اتعامل كمليمتر (أو القيمة المحددة في المشروع)."
            for s in report["sources"] if s["units_assumed"]]
    out += ["", "## 6. اللي ما اتفهمش", ""]
    lines = [f"- طبقة غير معروفة `{name}`: {n} عنصر" for name, n in report["unrecognized_layers"].items()]
    lines += [f"- {s['id']}: أنواع غير مدعومة: " + "، ".join(f"{k} × {v}" for k, v in s["unsupported"].items())
              for s in report["sources"] if s["unsupported"]]
    lines += [f"- {note}" for note in report["notes"]]
    out += lines or ["لا يوجد."]
    out += ["", "## 7. الكميات (تقريبية، من النموذج)", "", "| العنصر | العدد | الطول (م) | الحجم (م³) |",
            "|---|---|---|---|"]
    for cat, row in report["quantities"].items():
        out.append(f"| {NAMES.get(cat, cat)} | {row['count']} | {row.get('length_m', '-')} "
                   f"| {row.get('volume_m3', '-')} |")
    return "\n".join(out) + "\n"
