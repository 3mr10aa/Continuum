"""Ask before executing. Every building/editing operation declares the facts it needs."""
from __future__ import annotations

REQUIRED = {
    "line": ("points", "length"),
    "wall": ("points", "height", "thickness"),
    "rectangle": ("points", "width", "height"),
    "move": ("points", "coordinates"),
    "copy": ("points", "coordinates"),
    "rotate": ("points", "angle"),
    "extrude": ("height",),
    "create_level": ("height", "name"),
    "place_family": ("points", "family", "level"),
}

QUESTION = {
    "points": "which two points, and where are they?",
    "coordinates": "what coordinates (x, y, z) should it move to?",
    "length": "what length?",
    "height": "what height?",
    "thickness": "what thickness?",
    "width": "what width?",
    "angle": "what angle, and around which axis?",
    "name": "what name?",
    "family": "which family/type?",
    "level": "which level?",
}

class NeedsClarification(RuntimeError):
    def __init__(self, questions: list):
        self.questions = questions
        super().__init__("Needs clarification: " + "; ".join(questions))

class ClarificationGate:
    """Never execute blind: refuse the call and return the questions the user must answer."""

    def check(self, operation: str, facts: dict) -> list:
        need = REQUIRED.get(operation, ("points",))
        missing = []
        for key in need:
            value = (facts or {}).get(key)
            if value in (None, "", [], {}):
                missing.append(QUESTION.get(key, f"what is {key}?"))
        return missing

    def require_complete(self, operation: str, facts: dict) -> None:
        missing = self.check(operation, facts)
        if missing:
            raise NeedsClarification(missing)
