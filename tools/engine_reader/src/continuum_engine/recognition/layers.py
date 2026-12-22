from __future__ import annotations

import re
from ..models import ElementKind

# Conservative name-based hints. A layer name is evidence, not proof of an element's meaning.
_RULES = [
    (ElementKind.WALL, r"(^|[_ -])(WALL|WALLS|WALL-?EXT|PARTITION)([_ -]|$)"),
    (ElementKind.FLOOR, r"(^|[_ -])(FLOOR|SLAB)([_ -]|$)"),
    (ElementKind.DOOR, r"(^|[_ -])DOORS?([_ -]|$)"),
    (ElementKind.WINDOW, r"(^|[_ -])WINDOWS?([_ -]|$)"),
    (ElementKind.STAIR, r"(^|[_ -])(STAIR|STAIRS|STEPS)([_ -]|$)"),
    (ElementKind.COURT, r"(^|[_ -])(COURT|SPORTS|BASKETBALL|BADMINTON)([_ -]|$)"),
]


def layer_hint(layer_name: str) -> tuple[ElementKind, float]:
    name = re.sub(r"\s+", " ", (layer_name or "").upper()).strip()
    for kind, pattern in _RULES:
        if re.search(pattern, name):
            return kind, 0.55
    return ElementKind.UNKNOWN, 0.0
