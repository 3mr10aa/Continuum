# SPDX-License-Identifier: GPL-3.0-or-later
"""What a drawing is, before anything is drawn from it.

A reader that assumes every file is an architectural plan draws a foundation slab as a set
of walls. That mistake is not cosmetic: a raft and a footing are plates, and a plan of them
read as walls produces a building that does not exist. So the kind is decided first, from
evidence in the file, and the answer carries that evidence with it.

The four kinds this build names, and what each one means for the model:

* `plan` - an architectural floor plan: walls with openings cut through them.
* `slab` - a raft, a footing or a floor slab: closed plates, no walls.
* `section` - a cut through the building: the geometry is a stack, not a footprint.
* `detail` - one junction at a large scale: neither a plan nor a slab.
* `unknown` - the evidence did not settle it, and the evidence is what the answer carries.
"""
from __future__ import annotations

import re

_PLAN_WORDS = re.compile(r"m[ặa]t\s*b[ằa]ng|floor\s*plan|ground\s*plan|grundriss|plan\b|"
                         r"مسقط|مخطط|دور\s", re.I)
_SLAB_WORDS = re.compile(r"m[óo]ng|foundation|footing|raft|slab|لبشة|قواعد|أساسات|اساسات|"
                         r"bodenspiegel|sohle", re.I)
_SECTION_WORDS = re.compile(r"m[ặa]t\s*c[ắa]t|section|schnitt|قطاع|مقطع", re.I)
_DETAIL_WORDS = re.compile(r"chi\s*ti[ếe]t|detail|detailzeichnung|تفاصيل|تفصيلة", re.I)
_SLAB_LAYER = re.compile(r"slab|sohle|fundament|foundation|footing|m[óo]ng|لبشة|قاعدة", re.I)


def classify(drawing, plan: dict | None = None) -> dict:
    """The drawing's kind, with the evidence that decided it."""
    counts = (plan or {}).get("counts") or {}
    walls = counts.get("walls", 0)
    openings = counts.get("openings", 0)
    rooms = counts.get("rooms", 0)
    stairs = counts.get("stairs", 0)

    texts = [p.get("text") or "" for p in drawing.prims if p["type"] == "text"]
    joined = " | ".join(texts[:4000])
    layers = list(drawing.layers)
    evidence = []

    plan_words = _PLAN_WORDS.findall(joined)
    slab_words = _SLAB_WORDS.findall(joined)
    section_words = _SECTION_WORDS.findall(joined)
    detail_words = _DETAIL_WORDS.findall(joined)
    slab_layers = [name for name in layers if _SLAB_LAYER.search(name)]
    fills = sum(1 for p in drawing.prims if p.get("fill"))

    if plan_words:
        evidence.append(f"{len(plan_words)} title word(s) naming a plan: {plan_words[:3]}")
    if slab_words:
        evidence.append(f"{len(slab_words)} word(s) naming a slab or a foundation: {slab_words[:3]}")
    if section_words:
        evidence.append(f"{len(section_words)} word(s) naming a section: {section_words[:3]}")
    if detail_words:
        evidence.append(f"{len(detail_words)} word(s) naming a detail: {detail_words[:3]}")
    if slab_layers:
        evidence.append(f"layer(s) named for a slab or foundation: {slab_layers[:3]}")
    evidence.append(f"{walls} wall bodies, {openings} openings, {rooms} closed rooms, {stairs} stairs, "
                    f"{fills} filled boundaries")

    kind, confidence = "unknown", "low"
    if walls >= 20 and (rooms >= 3 or openings >= 5 or stairs >= 1):
        kind, confidence = "plan", "high" if rooms >= 3 and openings >= 5 else "medium"
    elif walls < 10 and (slab_words or slab_layers) and fills >= 3:
        kind, confidence = "slab", "high" if slab_words and slab_layers else "medium"
    elif section_words and walls < 20:
        kind, confidence = "section", "medium"
    elif detail_words and walls < 10:
        kind, confidence = "detail", "medium"
    elif walls >= 10:
        kind, confidence = "plan", "low"

    if kind == "unknown":
        evidence.append("no evidence settled the kind; the drawing is reported as unknown rather "
                        "than drawn as a guess")
    return {"kind": kind, "confidence": confidence, "evidence": evidence}
