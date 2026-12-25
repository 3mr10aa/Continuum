# SPDX-License-Identifier: GPL-3.0-or-later
"""A drawing name turned into a path, for the tests the `needs_drawing` hook cannot reach.

The hook in `conftest.py` reads the marker on a test and skips or fails by name. A test that
reads a drawing at module level - a constant, a table of expected counts - cannot carry a
marker, and those were the last places in this tree that named `/downloads` directly: a path on
the disk of whoever wrote the test, which passes there and nowhere else, or worse, skips with a
sentence that does not say which file it wanted.

Every name here comes from `ci/drawings/corpus.json`, and the folder from the variable that
file declares (`CONTINUUM_DRAWINGS_DIR`). A missing drawing skips with the file's own name and
the variable to set; `CONTINUUM_DRAWINGS_REQUIRED=1` turns that skip into a failure, which is
what a full local run does.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

CORPUS_FILE = Path(__file__).resolve().parents[4] / "ci" / "drawings" / "corpus.json"


def _entry(name: str) -> tuple[dict, dict]:
    corpus = json.loads(CORPUS_FILE.read_text(encoding="utf-8"))
    for entry in corpus["drawings"]:
        if entry["name"] == name:
            return corpus, entry
    raise LookupError(f"{name} is not in ci/drawings/corpus.json: a drawing a test needs is declared there")


def path_of(name: str) -> Path | None:
    """The file for this drawing, or None when the folder it lives in is not declared."""
    corpus, entry = _entry(name)
    if entry.get("env"):
        value = os.environ.get(entry["env"]) or None
        return Path(value) if value else None
    root = os.environ.get(corpus["root_env"]) or None
    return (Path(root) / entry["file"]) if root else None


def require(name: str) -> Path:
    """The file for this drawing, or a skip that names the file and the variable to set."""
    path = path_of(name)
    if path is not None and path.is_file():
        return path
    corpus, entry = _entry(name)
    where = f"{path}" if path is not None else entry["file"]
    variable = entry.get("env") or corpus["root_env"]
    why = (f"the {name} drawing is not on this machine ({where}): set {variable} to the folder "
           f"that holds it (declared in ci/drawings/corpus.json)")
    if os.environ.get("CONTINUUM_DRAWINGS_REQUIRED"):
        raise FileNotFoundError(why)
    pytest.skip(why, allow_module_level=True)
