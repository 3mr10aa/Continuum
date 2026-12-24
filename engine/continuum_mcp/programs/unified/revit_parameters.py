# SPDX-License-Identifier: GPL-3.0-or-later
"""A Revit built-in parameter id -> the name Autodesk publishes for it.

A .rvt element table carries each parameter's value and, for a built-in parameter, its
integer id. It does not carry the name: for a built-in parameter the name lives in Revit, not
in the file, so `rvt` reports `name: None` for every one of them. That is the fact the coverage
record carried as `partial_revit_element_parameters` - a word where a number belonged.

The names are published. Autodesk's Revit API reference lists every `BuiltInParameter` member
with its value and its UI label, and `tools/revit-builtin-parameters.py` reads that page and
writes `data/revit_builtin_parameters.json`. This module reads that file and answers one
question - what is this id called - and reports the fingerprint of the table that answered, so
a manifest says which table named its parameters.

An id the published table does not list has no name here. It is not guessed from a neighbouring
id, from the element class, or from the value: `name_of()` returns None and the caller counts
it. Autodesk's enumeration is not the whole of Revit's parameter space - internal parameters
carry ids that were never published - so a gap is expected, and it is reported with its count.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().with_name("data") / "revit_builtin_parameters.json"

#: The published page this table was generated from, and the one command that regenerates it.
GENERATOR = "tools/revit-builtin-parameters.py"


def fingerprint(entries: dict) -> str:
    """SHA-256 of the table's own content: one `id<TAB>name` line per member, sorted by id.

    The generator and `tests/test_revit_parameters.py` both call this, so the number in the
    file is computed the same way in both places and cannot be a remembered one.
    """
    lines = [f"{int(key)}\t{','.join(value['names'])}"
             for key, value in sorted(entries.items(), key=lambda kv: int(kv[0]))]
    return hashlib.sha256(("\n".join(lines) + "\n").encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def table() -> dict:
    """The whole table, read once. A missing file is an empty table with a reason, not a crash."""
    try:
        return json.loads(DATA.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"entries": {}, "members": 0, "source": None, "api_version": None,
                "sha256": None, "missing": f"{DATA.name} is not in this build"}


@lru_cache(maxsize=1)
def _by_id() -> dict:
    return {int(key): value for key, value in (table().get("entries") or {}).items()}


def names_of(parameter_id) -> list:
    """Every published name for the id. Autodesk's enum gives one id two names in one place."""
    try:
        entry = _by_id().get(int(parameter_id))
    except (TypeError, ValueError):
        return []
    return list(entry.get("names") or []) if entry else []


def name_of(parameter_id) -> str | None:
    """The published Revit name for a built-in parameter id, or None when it is not published."""
    names = names_of(parameter_id)
    return names[0] if names else None


def label_of(parameter_id) -> str | None:
    """The UI label Autodesk's page gives for the id (\"Cost\" for ALL_MODEL_COST), or None."""
    try:
        entry = _by_id().get(int(parameter_id))
    except (TypeError, ValueError):
        return None
    return entry.get("label") if entry else None


def describe() -> dict:
    """What a manifest needs to say about the table that named its parameters."""
    document = table()
    entries = document.get("entries") or {}
    return {"source": document.get("source"), "api_version": document.get("api_version"),
            "members": document.get("members"), "sha256": document.get("sha256"),
            "ids_with_two_published_names": sum(1 for v in entries.values()
                                                if len(v.get("names") or []) > 1),
            "generated_by": GENERATOR, "missing": document.get("missing")}


def check() -> list:
    """Problems with the table as it sits in the tree. Empty list means it checks out.

    Three things, and each one is a way the file could be wrong: the count it states is not
    the number of entries, the fingerprint it states is not the fingerprint of its entries, or
    an entry has no name.
    """
    document = table()
    entries = document.get("entries") or {}
    problems = []
    if document.get("missing"):
        problems.append(document["missing"])
        return problems
    if document.get("members") != len(entries):
        problems.append(f"members says {document.get('members')}, the table has {len(entries)}")
    if document.get("sha256") != fingerprint(entries):
        problems.append("the recorded sha256 is not the fingerprint of the entries")
    for key, value in entries.items():
        if not value.get("names"):
            problems.append(f"{key} has no name")
            break
    return problems
