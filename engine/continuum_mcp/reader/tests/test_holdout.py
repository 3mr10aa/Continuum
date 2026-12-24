# SPDX-License-Identifier: GPL-3.0-or-later
"""The holdout: every drawing in a folder, read or refused by name - and the table printed.

This is the test that runs where the converter lives (the Windows build carries dwg2dxf in its
payload). Point HOLDOUT_DIR at the folder of DWG/RVT files and it prints one line per file.
A refusal caused by a missing converter is reported as exactly that, never as a defect in the
drawing. The test fails only when a file refuses for a reason the reader cannot name.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from continuum_mcp.reader import Refusal, build_model

# The folder is declared once, in ci/drawings/corpus.json, and read through the same map the
# other drawing tests use: two places naming the corpus is how one of them goes stale.
from .conftest import DRAWINGS

HOLDOUT = DRAWINGS["holdout"]
SUFFIXES = {".dwg", ".dxf", ".rvt", ".ifc"}


@pytest.mark.needs_drawing("holdout")
def test_every_holdout_drawing_is_read_or_refused_by_name():
    files = sorted(p for p in HOLDOUT.rglob("*") if p.suffix.lower() in SUFFIXES)
    assert files, f"no drawings under {HOLDOUT}"
    rows, refused_unnamed = [], []
    for path in files:
        started = time.perf_counter()
        try:
            model = build_model(str(path))
            rows.append((path.name, "READ", f"{model['counts']['walls']} walls", time.perf_counter() - started))
        except Refusal as refusal:
            rows.append((path.name, "REFUSED", f"{refusal.code}: {refusal.message[:60]}",
                         time.perf_counter() - started))
            if not refusal.code or not refusal.message:
                refused_unnamed.append(path.name)
        except Exception as error:  # a crash is not a refusal and must not pass as one
            rows.append((path.name, "CRASHED", f"{type(error).__name__}: {error}", time.perf_counter() - started))
            refused_unnamed.append(path.name)
    print(f"\n{'file':50} {'result':9} {'why':40} ms")
    for name, result, why, seconds in rows:
        print(f"{name[:50]:50} {result:9} {why[:40]:40} {seconds * 1000:.0f}")
    read = sum(1 for row in rows if row[1] == "READ")
    print(f"\n{read}/{len(rows)} read · {len(rows) - read} refused")
    assert not refused_unnamed, f"refused without a name: {refused_unnamed}"
