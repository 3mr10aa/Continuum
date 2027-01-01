# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic coordination checks on the unified model.

Geometry only: this is NOT a structural design check and NOT a code-compliance
review. Every issue has a stable id (rule + element ids), so the same problem
keeps the same number from one revision to the next.
"""
from __future__ import annotations

import hashlib
import math

from . import geometry as g

MEP = ("pipe", "duct", "tray")
DEFAULT_RULES = {"tolerance": 10, "clearance": 50, "min_headroom": 2200, "door_clear_depth": 600,
                 "support_reach": 100}
ORDER = {"critical": 0, "major": 1, "minor": 2}
NAMES = {"wall": "حائط", "column": "عمود", "beam": "كمرة", "slab": "بلاطة", "door": "باب",
         "window": "شباك", "pipe": "ماسورة", "duct": "دكت", "tray": "حامل كابلات"}

RULES = {  # code: (severity, title, suggestion)
    "MEP_VS_COLUMN": ("critical", "تعارض مع عمود", "حرّك المسار حوالين العمود. ممنوع اختراق عمود بدون موافقة المصمم الإنشائي."),
    "MEP_VS_BEAM": ("critical", "تعارض مع كمرة", "انزّل المسار تحت الكمرة أو اعمل فتحة معتمدة من المصمم الإنشائي."),
    "MEP_VS_MEP": ("major", "تعارض بين خدمتين", "غيّر منسوب واحد منهم أو مساره (الصرف بالميول له الأولوية عادةً)."),
    "MEP_IN_SLAB": ("major", "خدمة داخل سُمك البلاطة", "راجع المنسوب أو حدّد فتحة/سليف في البلاطة."),
    "MEP_THROUGH_WALL": ("minor", "اختراق حائط", "أضف فتحة أو سليف في الرسومات، وراجع مقاومة الحريق للحائط."),
    "MEP_ACROSS_OPENING": ("major", "خدمة معدّية في فتحة باب أو شباك", "ارفع المسار فوق عتب الفتحة أو غيّر مكانه."),
    "CLEARANCE": ("minor", "مسافة خلوص أقل من المطلوب", "سيب مسافة للعزل والتعليق والصيانة."),
    "LOW_HEADROOM": ("major", "ارتفاع صافي قليل", "ارفع المسار أو غطّيه في مكان لا يمر فيه الناس."),
    "DOOR_OBSTRUCTED": ("major", "عمود قدام باب", "حرّك الباب أو راجع مكان العمود."),
    "OPENING_BLOCKED": ("major", "عمود داخل فتحة", "حرّك الفتحة أو العمود."),
    "OPENING_NO_HOST": ("minor", "باب/شباك غير راكب على حائط", "راجع مكان البلوك أو خطوط الحائط."),
    "BEAM_END_UNSUPPORTED": ("major", "طرف كمرة بدون ركيزة ظاهرة", "راجع مع المهندس الإنشائي: كابولي مقصود ولا عنصر ناقص؟"),
    "COLUMN_DISCONTINUOUS": ("critical", "عمود بدون عمود تحته", "راجع: عمود مزروع على كمرة/بلاطة أو خطأ في الرسم."),
    "COLUMN_OVERLAP": ("major", "عمودين متداخلين", "امسح المكرر أو صحّح المكان."),
    "ARCH_STRUCT_COLUMN_MISMATCH": ("major", "عمود المعماري لا يطابق الإنشائي", "وحّد مكان ومقاس العمود بين اللوحتين."),
    "DUPLICATE": ("minor", "عنصر مكرر", "امسح النسخة الزيادة."),
    "GRID_MISMATCH": ("critical", "محاور غير متطابقة بين لوحتين",
                      "وحّد نقطة الأصل أو اضبط offset/rotation للوحة في ملف المشروع."),
    "FILES_MISALIGNED": ("critical", "لوحة مش متطابقة مع باقي اللوحات", "وحّد نقطة الأصل أو اضبط offset/rotation في ملف المشروع."),
}


def _grid_ref(model, x, y):
    best = {}
    for grid in model["grids"]:
        (ax, ay), (bx, by) = grid["start"], grid["end"]
        axis = "v" if abs(by - ay) >= abs(bx - ax) else "h"
        distance = g.point_segment_distance((x, y), (ax, ay), (bx, by))
        if axis not in best or distance < best[axis][0]:
            best[axis] = (distance, grid["label"])
    return "-".join(best[a][1] for a in ("v", "h") if a in best)


def run_checks(model: dict, rules: dict | None = None) -> list:
    r = {**DEFAULT_RULES, **(rules or {})}
    tol = r["tolerance"]
    issues = {}
    levels = {lv["id"]: lv for lv in model["levels"]}

    def report(code, elements, point, detail, severity=None, level=None, z_based=False):
        ids = sorted(e["id"] for e in elements)
        key = code + "|" + "|".join(ids or [detail])
        issue_id = "UB-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8].upper()
        base_severity, title, suggestion = RULES[code]
        issues[issue_id] = {
            "id": issue_id, "rule": code, "severity": severity or base_severity, "title": title,
            "detail": detail, "suggestion": suggestion, "elements": ids,
            "level": level or (elements[0]["level"] if elements else ""),
            "location": [round(point[0]), round(point[1]), round(point[2])],
            "grid": _grid_ref(model, point[0], point[1]),
            "depends_on_assumption": bool(z_based and any(
                {"z", "size", "depth"} & set(e["assumed"]) for e in elements))}

    def center(e):
        c = g.centroid(e["footprint"])
        return (c[0], c[1], (e["z0"] + e["z1"]) / 2)

    def label(e):
        return f"{NAMES.get(e['category'], e['category'])} ({e['source']['drawing']}/{e['source']['handle']})"

    elements = [e for e in model["elements"] if e["category"] != "space"]
    by_id = {e["id"]: e for e in elements}
    boxes = {e["id"]: g.bbox(e["footprint"]) for e in elements}

    # ---- pairs: sweep on x so that far-apart elements are never compared
    solid = sorted((e for e in elements if e["category"] not in ("door", "window")
                    and not e["props"].get("reference")), key=lambda e: boxes[e["id"]][0])
    reach = r["clearance"]
    for i, a in enumerate(solid):
        ax0, ay0, ax1, ay1 = boxes[a["id"]]
        for b in solid[i + 1:]:
            bx0, by0, bx1, by1 = boxes[b["id"]]
            if bx0 > ax1 + reach:
                break
            if by0 > ay1 + reach or by1 < ay0 - reach or min(a["z1"], b["z1"]) - max(a["z0"], b["z0"]) < -reach:
                continue
            _pair(a, b, r, tol, report, label)

    # ---- openings against services and columns
    for o in (e for e in elements if e["category"] in ("door", "window")):
        host = by_id.get(o["props"]["host"])
        if host is None:
            report("OPENING_NO_HOST", [o], center(o), f"{label(o)} مش على أي حائط.")
            continue
        for e in solid:
            z_overlap = min(o["z1"], e["z1"]) - max(o["z0"], e["z0"])
            if e["category"] in MEP and z_overlap > tol and _plan_overlap(o, e) > tol * tol:
                report("MEP_ACROSS_OPENING", [o, e], center(o), f"{label(e)} معدّية في {label(o)}.", z_based=True)
            if e["category"] == "column" and z_overlap > tol:
                if _plan_overlap(o, e) > tol * tol * 10:
                    report("OPENING_BLOCKED", [o, e], center(o), f"{label(e)} داخل {label(o)}.")
                elif o["category"] == "door":
                    u = g.unit(g.sub(host["props"]["end"], host["props"]["start"]))
                    c = g.centroid(o["footprint"])
                    half = o["props"]["width"] / 2 - tol
                    zone = g.run_footprint((c[0] - u[0] * half, c[1] - u[1] * half),
                                           (c[0] + u[0] * half, c[1] + u[1] * half),
                                           host["props"]["thickness"] + 2 * r["door_clear_depth"])
                    if g.overlap_area(zone, e["footprint"]) > 100:
                        report("DOOR_OBSTRUCTED", [o, e], center(o),
                               f"{label(e)} على بُعد أقل من {r['door_clear_depth']} مم قدام {label(o)}.")

    # ---- single elements
    order = [lv["id"] for lv in model["levels"]]
    columns = [e for e in elements if e["category"] == "column" and not e["props"].get("reference")]
    supports = [e for e in elements if e["category"] in ("column", "wall", "beam")
                and not e["props"].get("reference")]
    for e in elements:
        if e["category"] in MEP:
            clear = e["z0"] - levels[e["level"]]["elevation"]
            if clear < r["min_headroom"] - tol:
                report("LOW_HEADROOM", [e], center(e),
                       f"أسفل {label(e)} على ارتفاع {clear:.0f} مم (الحد {r['min_headroom']} مم).", z_based=True)
        if e["category"] == "beam":
            for end in ("start", "end"):
                p = e["props"][end]
                held = any(s is not e and s["z1"] >= e["z0"] - r["support_reach"]
                           and s["z0"] < e["z1"]
                           and (g.point_in_polygon(p, s["footprint"]) or _edge_distance(p, s["footprint"])
                                <= r["support_reach"]) for s in supports)
                if not held:
                    report("BEAM_END_UNSUPPORTED", [e], (p[0], p[1], e["z0"]),
                           f"طرف {label(e)} عند ({p[0]:.0f}, {p[1]:.0f}) مش مرتكز على عمود أو حائط أو كمرة.")
                    break
        if e["category"] == "column" and not e["props"].get("reference"):
            index = order.index(e["level"])
            below = [c for c in columns if index and c["level"] == order[index - 1]]
            size = abs(g.area(e["footprint"]))
            if below and not any(_plan_overlap(e, c) >= 0.5 * min(size, abs(g.area(c["footprint"])))
                                 for c in below):
                report("COLUMN_DISCONTINUOUS", [e], center(e), f"{label(e)} مفيش تحته عمود في الدور اللي تحت.")

    # ---- architectural column references against the structural columns
    for a in (e for e in elements if e["category"] == "column" and e["props"].get("reference")):
        same = [c for c in columns if c["level"] == a["level"]]
        ab = boxes[a["id"]]
        if not any(all(abs(x - y) <= 25 for x, y in zip(ab, boxes[c["id"]])) for c in same):
            nearest = min(same, key=lambda c: math.dist(g.centroid(c["footprint"]), g.centroid(a["footprint"])))
            off = math.dist(g.centroid(nearest["footprint"]), g.centroid(a["footprint"]))
            report("ARCH_STRUCT_COLUMN_MISMATCH", [a, nearest], center(a),
                   f"أقرب عمود إنشائي لـ {label(a)} بعيد {off:.0f} مم أو مقاسه مختلف.")

    # ---- drawings on the same level must occupy the same place
    # ---- the same grid line drawn in two places: the drawings are not registered
    for c in model.get("grid_conflicts") or []:
        report("GRID_MISMATCH", [], (c["at"][0], c["at"][1], 0),
               f"محور {c['label']} في لوحة {c['drawing']} بعيد {c['distance_mm']:.0f} مم عن نفس المحور "
               f"في لوحة {c['against']}.", level=c["level"])

    for source in model["sources"]:
        others = [s["bbox"] for s in model["sources"] if s is not source and s["level"] == source["level"]
                  and s["bbox"]]
        box = source["bbox"]
        if box and others and not any(box[0] <= o[2] and o[0] <= box[2] and box[1] <= o[3] and o[1] <= box[3]
                                      for o in others):
            report("FILES_MISALIGNED", [], ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 0),
                   f"اللوحة {source['id']} ({source['file']}) مش متقاطعة مع أي لوحة في نفس الدور.",
                   level=source["level"])

    return sorted(issues.values(), key=lambda i: (ORDER[i["severity"]], i["rule"], i["id"]))


def _edge_distance(p, poly):
    return min(g.point_segment_distance(p, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


def _plan_overlap(a, b):
    if g.is_convex(a["footprint"]) or g.is_convex(b["footprint"]):
        return g.overlap_area(a["footprint"], b["footprint"])
    return 0.0


def _connected(a, b, tol):
    """Same service joining end-to-end or as a tee: a fitting, not a clash."""
    if a["category"] != b["category"] or a["discipline"] != b["discipline"]:
        return False
    if abs((a["z0"] + a["z1"]) - (b["z0"] + b["z1"])) / 2 > tol * 5:
        return False
    for first, second in ((a, b), (b, a)):
        for end in ("start", "end"):
            if g.point_segment_distance(first["props"][end], second["props"]["start"],
                                        second["props"]["end"]) <= tol * 5:
                return True
    return False


def _pair(a, b, r, tol, report, label):
    cats = {a["category"], b["category"]}
    service = a if a["category"] in MEP else b if b["category"] in MEP else None
    if service is None:
        if cats == {"column"} or cats == {"wall"}:
            small = min(abs(g.area(a["footprint"])), abs(g.area(b["footprint"])))
            shared = _plan_overlap(a, b)
            if min(a["z1"], b["z1"]) - max(a["z0"], b["z0"]) > tol:
                if shared > 0.8 * small:
                    report("DUPLICATE", [a, b], _mid(a, b), f"{label(a)} و{label(b)} فوق بعض.")
                elif cats == {"column"} and shared > tol * tol:
                    report("COLUMN_OVERLAP", [a, b], _mid(a, b), f"{label(a)} متداخل مع {label(b)}.")
        return
    other = b if service is a else a
    z_overlap = min(a["z1"], b["z1"]) - max(a["z0"], b["z0"])
    z_hit = z_overlap > tol
    hit = z_hit and _plan_overlap(a, b) > tol * tol
    point = _mid(a, b)
    if other["category"] in MEP:
        if hit and not _connected(a, b, tol):
            report("MEP_VS_MEP", [a, b], point,
                   f"{label(a)} و{label(b)} متداخلين رأسيًا {z_overlap:.0f} مم.", z_based=True)
    elif other["category"] in ("column", "beam"):
        code = "MEP_VS_COLUMN" if other["category"] == "column" else "MEP_VS_BEAM"
        if hit:
            report(code, [a, b], point,
                   f"{label(service)} داخلة في {label(other)}، تداخل رأسي {z_overlap:.0f} مم.", z_based=True)
        else:
            plan = g.polygon_distance(a["footprint"], b["footprint"])
            gap = math.hypot(plan, max(0.0, -z_overlap))
            if gap < r["clearance"] - tol:
                report("CLEARANCE", [a, b], point,
                       f"المسافة بين {label(service)} و{label(other)} حوالي {gap:.0f} مم.", z_based=True)
    elif other["category"] == "slab" and hit:
        report("MEP_IN_SLAB", [a, b], point, f"{label(service)} داخل {label(other)}.", z_based=True)
    elif other["category"] == "wall" and hit:
        small = service["category"] == "pipe" and service["props"]["width"] <= 100
        report("MEP_THROUGH_WALL", [a, b], point, f"{label(service)} بتخترق {label(other)}.",
               severity="minor" if small else "major", z_based=True)


def _mid(a, b):
    """Middle of the overlap (or of the gap) between two elements."""
    fa, fb = a["footprint"], b["footprint"]
    shared = g.clip_convex(fa, fb) if g.is_convex(fb) else g.clip_convex(fb, fa) if g.is_convex(fa) else []
    if len(shared) >= 3:
        x, y = g.centroid(shared)
    else:
        (x1, y1), (x2, y2) = g.centroid(fa), g.centroid(fb)
        x, y = (x1 + x2) / 2, (y1 + y2) / 2
    return (x, y, (max(a["z0"], b["z0"]) + min(a["z1"], b["z1"])) / 2)
