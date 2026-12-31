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
* `elevation` - a face of the building seen from outside: a skyline, no closed rooms.
* `projection` - a view that is not a floor plan: an isometric, an axon, a roof view.
* `unknown` - the evidence did not settle it, and the evidence is what the answer carries.

The kind says what the drawing is; the discipline says whose it is. An architectural floor
plan and a structural floor plan are the same kind and not the same drawing: one is walls and
rooms, the other is beams and cores. The discipline is read from the layer names the file
itself carries, and it is `unknown` when they say nothing - a guess here would relabel a
structural drawing as an architectural one, which is the sort of quiet wrong that costs a
person the drawing they were reading.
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
_ELEVATION_WORDS = re.compile(r"ansicht|elevation|facade|fa[cç]ade|واجهة|واجهه", re.I)
_PROJECTION_WORDS = re.compile(r"axon|isometr|perspectiv|مسقط|منظور|اكسونومتري", re.I)

# The discipline, from the layer names the drawing carries. These are the prefixes the
# drawing conventions use, not a list of one office's layer names.
_DISCIPLINE_PREFIX = (
    ("architectural", re.compile(r"^(a[_-]|arch|aia|ar-)", re.I)),
    ("structural", re.compile(r"^(s[_-]|str|st-|concrete|beton|bewehrung)", re.I)),
    ("mechanical", re.compile(r"^(m[_-]|hvac|mech)", re.I)),
    ("electrical", re.compile(r"^(e[_-]|elek|elec)", re.I)),
    ("plumbing", re.compile(r"^(p[_-]|sanit|plumb)", re.I)),
)


def classify(drawing, plan: dict | None = None) -> dict:
    """The drawing's kind, with the evidence that decided it."""
    counts = (plan or {}).get("counts") or {}
    walls = counts.get("walls", 0)
    openings = counts.get("openings", 0)
    rooms = counts.get("rooms", 0)
    stairs = counts.get("stairs", 0)

    # Every text the drawing carries. The first 4,000 was a cap that dropped the rest in silence:
    # on a drawing with more than 4,000 texts the kind it was given depended on where in the file
    # its title happened to fall, and nothing said the words had been cut. The count travels with
    # the answer so the words behind it are a number a reader can check.
    texts = [p.get("text") or "" for p in drawing.prims if p["type"] == "text"]
    joined = " | ".join(texts)
    layers = list(drawing.layers)
    evidence = []

    plan_words = _PLAN_WORDS.findall(joined)
    slab_words = _SLAB_WORDS.findall(joined)
    section_words = _SECTION_WORDS.findall(joined)
    detail_words = _DETAIL_WORDS.findall(joined)
    elevation_words = _ELEVATION_WORDS.findall(joined)
    projection_words = _PROJECTION_WORDS.findall(joined)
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
    if elevation_words:
        evidence.append(f"{len(elevation_words)} word(s) naming an elevation: {elevation_words[:3]}")
    if projection_words:
        evidence.append(f"{len(projection_words)} word(s) naming a projection: {projection_words[:3]}")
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
    elif elevation_words and rooms == 0:
        kind, confidence = "elevation", "medium"
    elif projection_words and rooms == 0 and walls < 20:
        kind, confidence = "projection", "medium"
    elif walls >= 10:
        kind, confidence = "plan", "low"

    if kind == "unknown":
        evidence.append("no evidence settled the kind; the drawing is reported as unknown rather "
                        "than drawn as a guess")
    return {"kind": kind, "confidence": confidence, "evidence": evidence,
            "texts_read": len(texts), "texts_dropped": 0,
            "discipline": discipline(drawing, plan)}


def discipline(drawing, plan: dict | None = None) -> dict:
    """Whose drawing it is, from the layers it names - with the count that decided it.

    Architectural and structural floor plans are the same kind and not the same drawing, and
    the difference is in the layer names the file carries. The answer is `unknown` when those
    names say nothing: naming one would be a guess about the discipline of the drawing, and a
    person reading a structural plan as an architectural one is misled in a way they cannot see.
    """
    counts: dict[str, int] = {}
    for prim in drawing.prims:
        layer = prim.get("layer") or ""
        for name, pattern in _DISCIPLINE_PREFIX:
            if pattern.match(layer):
                counts[name] = counts.get(name, 0) + 1
                break
    total = len(drawing.prims)
    if not counts:
        return {"name": "unknown", "confidence": "high",
                "evidence": f"none of the {total} primitives sits on a layer that names a discipline"}
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    name, count = ranked[0]
    share = count / total if total else 0.0
    return {"name": name, "confidence": "high" if share >= 0.6 else "low",
            "evidence": f"{count} of {total} primitives on {name} layers "
                        f"({', '.join(f'{n}:{c}' for n, c in ranked[:4])})"}
