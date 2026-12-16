"""What an element the reader cannot name is called, once a person has said so.

The reader recognises three things: walls (parallel lines on a wall layer), openings
(door and window blocks) and columns (closed shapes on a column layer). Everything
else in a drawing - dimensions, text, hatches, blocks from another office's standard -
comes back as `unknown`, and it stays unknown until somebody defines it.

The definition is keyed on what the drawing itself carries, not on the file: the layer
name and the entity type (and the block name for an insert). So a definition given once
applies to every later drawing with the same key, in any file, which is the rule Amr
set: define it once and it applies across the system. A definition outranks the
reader's own guess, because it is the person's answer and not a pattern.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

KINDS = {
    "wall": "حيطة",
    "column": "عمود",
    "beam": "كمرة",
    "stair": "سلم",
    "foundation": "أساس",
    "slab": "بلاطة",
    "room": "غرفة",
    "opening": "فتحة",
    "dimension": "بُعد",
    "text": "نص",
    "hatch": "تهشير",
    "annotation": "ملاحظة",
    "other": "أخرى",
}


def store_path() -> Path:
    """The one file the definitions live in, beside the engine's other data."""
    named = os.environ.get("CONTINUUM_DEFINITIONS", "").strip()
    if named:
        return Path(named)
    root = os.environ.get("CONTINUUM_DATA_DIR", "").strip()
    if root:
        return Path(root) / "definitions.json"
    return Path.home() / ".continuum" / "definitions.json"


def load(path: Path | None = None) -> dict:
    file = path or store_path()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def save(entries: dict, path: Path | None = None) -> None:
    file = path or store_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(file)


def define(key: str, term: str, kind: str = "other", note: str = "", path: Path | None = None) -> dict:
    """One definition, written down. The key is what the drawing carries."""
    k = (key or "").strip()
    t = (term or "").strip()
    if not k:
        raise ValueError("a definition needs the key the drawing carries (layer and type)")
    if not t:
        raise ValueError("a definition needs a name")
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; one of: {', '.join(sorted(KINDS))}")
    entries = load(path)
    entries[k] = {
        "term": t,
        "kind": kind,
        "kind_ar": KINDS[kind],
        "note": note.strip(),
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save(entries, path)
    return {"key": k, **entries[k]}


def apply(unknown: list[dict], path: Path | None = None) -> list[dict]:
    """The same list, with every key a person has already defined named."""
    entries = load(path)
    out = []
    for row in unknown:
        row = dict(row)
        hit = entries.get(row.get("key", ""))
        if hit:
            row["defined"] = True
            row["term"] = hit.get("term", "")
            row["kind"] = hit.get("kind", "other")
            row["kind_ar"] = hit.get("kind_ar", KINDS["other"])
        else:
            row["defined"] = False
            row["term"] = ""
            row["kind"] = ""
            row["kind_ar"] = "غير معروف"
        out.append(row)
    return out
