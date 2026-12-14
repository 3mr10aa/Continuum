"""One vocabulary, in one place, sent to every model and every transcription.

Amr's instruction, 14 December 2026: the same list applies to every model - cloud
or local - so a term is spelled the same way everywhere, and it is the prompt for
speech so the recogniser prefers his words over a guess that sounds like them.

The point is consistency, not correctness: "Revit" and "MCB" come back as
themselves rather than as "ريفت" or "MBCB". A term the person adds joins the list
immediately, from the same file, with no restart.

Nothing here is written to the run log per call: the list is static text and the
person's additions live in one small file.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

# The engineering vocabulary. It is data: adding a term is a line here, and the
# person's own additions are appended from their file, not merged into this one.
BUILT_IN = [
    "Revit", "AutoCAD", "Civil 3D", "Autodesk", "AnyDesk", "MCB", "CNC", "CTC",
    "DWG", "RVT", "rebar", "column", "beam", "slab", "section", "elevation",
    "infrastructure", "calculator", "server", "AI agent", "Instinct",
]

_lock = threading.Lock()


def _store_path() -> Path:
    import os
    override = os.environ.get("CONTINUUM_TERMS_PATH")
    if override:
        return Path(override)
    return Path(os.environ.get("CONTINUUM_HOME", ".")) / "terms.json"


def _read_user_terms() -> list[str]:
    path = _store_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    terms = data.get("terms") if isinstance(data, dict) else None
    return [str(t) for t in terms if str(t).strip()] if isinstance(terms, list) else []


def terms() -> list[str]:
    """Built-in terms followed by the person's own, each once, in that order."""
    seen, out = set(), []
    for term in BUILT_IN + _read_user_terms():
        key = term.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(term.strip())
    return out


def add(term: str) -> list[str]:
    """Add one term for every model at once. It is in effect on the next call."""
    term = (term or "").strip()
    if not term:
        return terms()
    with _lock:
        current = _read_user_terms()
        if term.lower() not in {t.lower() for t in current}:
            current.append(term)
            path = _store_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"terms": current}, ensure_ascii=False, indent=1), encoding="utf-8")
    return terms()


def vocabulary_note() -> str:
    """The instruction every chat model gets, cloud or local, as one system line."""
    return (
        "Preferred vocabulary: write these exactly as spelled here, in Latin script, "
        "and do not transliterate or correct them: "
        + ", ".join(terms())
        + "."
    )


def transcription_prompt() -> str:
    """What a speech model gets as its prompt: the same words, comma separated."""
    return ", ".join(terms())
