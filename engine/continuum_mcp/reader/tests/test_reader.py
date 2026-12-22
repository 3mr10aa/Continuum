# SPDX-License-Identifier: GPL-3.0-or-later
"""The reader's own contract: one reading, a complete ledger, and refusals that name why."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from continuum_mcp.reader import Refusal, build_model, classify, open_drawing, recognise

DRAWING = Path("/downloads/26-3-fb5024a9.dxf")
GROUND_TRUTH = {"walls": 200, "doors": 87, "windows": 32, "columns": 99, "stairs": 4, "plates": 20}

needs_drawing = pytest.mark.skipif(not DRAWING.exists(), reason="the 26-3 drawing is not on this machine")


@needs_drawing
def test_the_numbers_come_from_one_reading():
    model = build_model(str(DRAWING))
    counts = model["counts"]
    for key, expected in GROUND_TRUTH.items():
        assert counts[key] == expected, f"{key}: {counts[key]} != {expected}"
    assert counts["openings"] == counts["doors"] + counts["windows"]


@needs_drawing
def test_every_primitive_is_read_or_named():
    """Amr's rule as a test: a drawing with an unread element fails, it does not warn."""
    model = build_model(str(DRAWING))
    ledger = model["ledger"]
    assert ledger["complete"] is True, ledger["unread"]
    assert ledger["unread"] == []
    read = sum(v["read"] for v in ledger["types"].values())
    unread = sum(v["unread"] for v in ledger["types"].values())
    assert read + unread == ledger["primitives"]
    assert ledger["expansion"]["max_depth"] >= 1


@needs_drawing
def test_the_plan_is_classified_before_it_is_drawn():
    drawing = open_drawing(str(DRAWING))
    plan = recognise(drawing)
    verdict = classify(drawing, plan)
    assert verdict["kind"] == "plan"
    assert verdict["confidence"] in ("high", "medium")
    assert verdict["evidence"], "a kind without evidence is a guess"


@needs_drawing
def test_reading_the_drawing_stays_inside_the_budget():
    started = time.perf_counter()
    build_model(str(DRAWING))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    assert elapsed_ms < 2500.0, f"one reading took {elapsed_ms:.0f} ms"


def test_a_dwg_without_a_converter_is_refused_by_name(tmp_path):
    fake = tmp_path / "drawing.dwg"
    fake.write_bytes(b"AC1032" + b"\0" * 64)
    with pytest.raises(Refusal) as refused:
        open_drawing(str(fake))
    assert refused.value.code in ("dwg_needs_converter", "read_failed")
    assert "dwg2dxf" in refused.value.message or "LibreDWG" in refused.value.message


def test_a_picture_is_refused_by_name(tmp_path):
    picture = tmp_path / "scan.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    with pytest.raises(Refusal) as refused:
        open_drawing(str(picture))
    assert refused.value.code == "raster_needs_vector"


def test_a_revit_model_is_refused_for_its_geometry_not_the_whole_file(tmp_path):
    # A Revit model is a compound file, and its own streams are readable without Revit: the
    # version that wrote it, the streams it keeps. What is not readable is the geometry, and
    # the refusal has to say that - "needs Revit" described the file as unopenable, which was
    # wrong about a file this build had already read the header of.
    model = tmp_path / "building.rvt"
    model.write_bytes(b"\0" * 64)  # not a compound file, so there are no streams to report
    with pytest.raises(Refusal) as refused:
        open_drawing(str(model))
    assert refused.value.code == "rvt_geometry_unpublished"
    assert "not published" in refused.value.message
    assert "Export it from Revit as IFC or DXF" in refused.value.message


def test_a_broken_sort_table_still_reads(tmp_path):
    """LibreDWG writes a SORTENTSTABLE with 331 where DXF wants 5; the reader must not care."""
    broken = tmp_path / "broken.dxf"
    broken.write_text(
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n0\nSORTENTSTABLE\n5\n1F\n330\n1F\n100\nAcDbSortentsTable\n"
        "330\n1F\n331\n2A\n331\n2B\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\nA-WALL\n10\n0\n20\n0\n11\n5000\n21\n0\n"
        "0\nLINE\n8\nA-WALL\n10\n0\n20\n200\n11\n5000\n21\n200\n"
        "0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    drawing = open_drawing(str(broken))
    plan = recognise(drawing)
    assert plan["counts"]["walls"] == 1
    assert plan["walls"][0]["thickness"] == pytest.approx(200.0, abs=1.0)
