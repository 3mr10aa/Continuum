"""A drawing that declares no unit is solved from the drawing, and the page says so.

Amr's rule (stated 8 December): a drawing with no declared unit is solved from the drawing's
own source - the point positions - not guessed and not left wrong. The reader had one default,
millimetres, and on his file that put a 200 mm wall in as 0.2 units, under the thickness band
that accepts a pair as a wall (50-600 mm, model.py:49), so every real wall was discarded and
whatever else paired was called a wall: two to four on a building with seven.

These tests hold the rule to its two halves: his geometry read as metres gives every wall, and
a millimetre drawing with a large extent still reads as millimetres. Both cases also have to
carry the numbers the page prints, because a size that came from a rule must never read as if
the file had said it.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.core_geometry import read_drawing  # noqa: E402
from continuum_mcp.programs.autodesk.tools.dxf import decide_by_extent  # noqa: E402

# His drawing in one unit: a 58.5 x 34.5 building, walls 0.2 thick, three partitions - seven
# wall pairs in all. Scaled by 1000 it is the same drawing in millimetres.
SEGMENTS = [
    ((0, 0), (58.5, 0)), ((0.0, 0.2), (58.5, 0.2)),
    ((0, 34.5), (58.5, 34.5)), ((0.0, 34.7), (58.5, 34.7)),
    ((0, 0), (0, 34.5)), ((-0.2, 0.0), (-0.2, 34.5)),
    ((58.5, 0), (58.5, 34.5)), ((58.3, 0.0), (58.3, 34.5)),
    ((20, 0), (20, 15)), ((19.8, 0.0), (19.8, 15.0)),
    ((20, 15), (40, 15)), ((20.0, 15.2), (40.0, 15.2)),
    ((40, 0), (40, 15)), ((39.8, 0.0), (39.8, 15.0)),
]


def _drawing(scale: float = 1.0, header: list[str] | None = None) -> str:
    lines = ["0", "SECTION", "2", "HEADER"] + (header or []) + ["0", "ENDSEC",
             "0", "SECTION", "2", "ENTITIES"]
    for (x0, y0), (x1, y1) in SEGMENTS:
        lines += ["0", "LINE", "8", "A-WALL",
                  "10", f"{x0 * scale:g}", "20", f"{y0 * scale:g}",
                  "11", f"{x1 * scale:g}", "21", f"{y1 * scale:g}"]
    return "\n".join(lines + ["0", "ENDSEC", "0", "EOF"]) + "\n"


def _written(tmp_path, name: str, **kw) -> Path:
    path = tmp_path / name
    path.write_text(_drawing(**kw), encoding="utf-8")
    return path


def test_a_drawing_that_declares_nothing_is_read_from_its_own_extent(tmp_path):
    read = read_drawing(str(_written(tmp_path, "metres.dxf")))
    rule = read["units_detail"]

    # 58.5 units across is 58.5 m as metres and 5.85 cm as millimetres: one of those is a
    # building and the other is a chip, so the drawing itself decides.
    assert rule["declared"] is False
    assert rule["scale_to_mm"] == 1000.0, rule
    assert rule["extent_units"] == 58.7, rule
    assert rule["size_as_metres_m"] == 58.7 and rule["size_as_millimetres_m"] == 0.0587, rule
    # And it says which reading it took, with the numbers, for the header to print.
    assert "58.7" in rule["rule"] and "metres" in rule["rule"] and "millimetres" in rule["rule"], rule

    # Every wall, including the three partitions: the defect this rule removes was that a
    # 200 mm wall arrived as 0.2 and fell under the band, leaving two to four.
    assert read["counts"]["walls"] == 7, read["counts"]
    # And every wall says which layer it came from: when no layer on the file is named like a
    # wall the reader uses every layer, so without this a wall traced out of a centre line looks
    # exactly like one traced out of the wall layer.
    assert read["layer_roles"].get("A-WALL") == "wall", read["layer_roles"]
    thicknesses = sorted({w["thickness"] for w in read["model"]["walls"]})
    assert thicknesses == [200.0], thicknesses


def test_the_same_drawing_in_millimetres_still_reads_as_millimetres(tmp_path):
    # The header is passed here, because the assertion below is about a file that declares its
    # unit: without it the file states nothing, and the old default in the source map reported
    # it as "declared" anyway - so this test asserted a declaration the file never made. The
    # default is "unknown" now and the file says what it is.
    read = read_drawing(str(_written(tmp_path, "mm.dxf", scale=1000.0,
                                      header=["9", "$INSUNITS", "70", "4"])))
    rule = read["units_detail"]
    # The file states $INSUNITS, so the unit is the file's and not a measurement of ours.
    assert rule["declared"] is True
    assert rule["scale_to_mm"] == 1.0, rule
    assert rule["extent_units"] == 58700.0, rule
    assert rule["rule"].startswith("declared as"), rule["rule"]


def test_declared_units_win_over_the_extent(tmp_path):
    read = read_drawing(str(_written(tmp_path, "declared.dxf", header=["9", "$INSUNITS", "70", "6"])))
    assert read["units_detail"]["declared"] is True
    assert read["units_detail"]["scale_to_mm"] == 1000.0, read["units_detail"]


def test_metric_measurement_alone_still_means_millimetres(tmp_path):
    # $MEASUREMENT 1 says the file was drawn in the metric system, which is not the same as
    # naming a unit: metric can be metres or millimetres. It gives millimetres as the default,
    # and the walls keep the last word - a unit that makes no walls is not the file's unit.
    mm = read_drawing(str(_written(tmp_path, "metric-mm.dxf",
                                  header=["9", "$MEASUREMENT", "70", "1"], scale=1000.0)))
    assert mm["units_detail"]["scale_to_mm"] == 1.0, mm["units_detail"]
    # The same declaration on a drawing whose walls only make sense in metres: the walls win,
    # and the record says the unit was read from them rather than from the file.
    metres = read_drawing(str(_written(tmp_path, "metric-m.dxf",
                                       header=["9", "$MEASUREMENT", "70", "1"])))
    detail = metres["units_detail"]
    assert detail["scale_to_mm"] == 1000.0, detail
    assert detail["source"] == "derived" and detail["derived_from_walls"] is True, detail


def test_a_drawing_that_is_not_a_plan_produces_no_walls_and_says_what_it_is(tmp_path):
    # The old test held the right property in the wrong way: it asked for a refusal. Refusing was
    # tried and removed - a section, a detail, a raft, a site map and a services plan are all
    # drawings, and every one of them was refused before it was ever drawn (core_geometry.py:143).
    # What matters is not that the reader says no: it is that it does not invent walls. A drawing
    # that is not a plan produces zero walls, and the kind it is given says what it is, so a
    # person reads "this is a detail", not an error.
    #
    # The rule that came before it is unchanged: a drawing that is no building either way keeps
    # millimetres and says that neither reading is a building.
    rule = decide_by_extent(0.587, {"declared": False, "scale_to_mm": 1.0, "pending_extent": True})
    assert rule["scale_to_mm"] == 1.0, rule
    assert "neither reading is a building" in rule["rule"], rule
    assert "pending_extent" not in rule, rule

    read = read_drawing(str(_written(tmp_path, "chip.dxf", scale=0.01)))
    assert read["counts"]["walls"] == 0, read["counts"]
    assert read["kind"], read
    assert read["kind"] != "plan", read["kind"]


def test_a_centre_line_is_not_counted_beside_the_wall_drawn_around_it(tmp_path):
    # A centre line is not a wall: the wall is drawn around it. The old test read two lines on
    # CEN as a wall, which is the reader inventing a wall out of an axis - the same defect the
    # extent rule exists for, one layer down.
    #
    # What the reader actually does, measured rather than assumed: when the file has a layer
    # named like a wall, only that layer makes walls, so the axis contributes nothing; when no
    # layer is named like a wall it falls back to every layer, and then two CEN lines pair into
    # one wall - a documented fallback (the note in the read says the page's own recogniser found
    # none), not a wall invented beside a real one. Both halves are held here so neither can
    # change silently.
    with_wall = tmp_path / "cen-wall.dxf"
    with_wall.write_text("\n".join(["0", "SECTION", "2", "ENTITIES",
                                    "0", "LINE", "8", "CEN", "10", "0", "20", "100", "11", "58500", "21", "100",
                                    "0", "LINE", "8", "A-WALL", "10", "0", "20", "0", "11", "58500", "21", "0",
                                    "0", "LINE", "8", "A-WALL", "10", "0", "20", "200", "11", "58500", "21", "200",
                                    "0", "ENDSEC", "0", "EOF"]) + "\n", encoding="utf-8")
    read = read_drawing(str(with_wall))
    assert read["counts"]["walls"] == 1, read["counts"]
    assert read["layer_roles"].get("CEN") != "wall", read["layer_roles"]

    axis_only = tmp_path / "cen.dxf"
    axis_only.write_text("\n".join(["0", "SECTION", "2", "ENTITIES",
                                    "0", "LINE", "8", "CEN", "10", "0", "20", "0", "11", "58500", "21", "0",
                                    "0", "LINE", "8", "CEN", "10", "0", "20", "200", "11", "58500", "21", "200",
                                    "0", "ENDSEC", "0", "EOF"]) + "\n", encoding="utf-8")
    fallback = read_drawing(str(axis_only))
    # No wall layer in the file at all: the reader says so, and what it pairs is named as a
    # fallback rather than presented as a wall the drawing stated.
    assert fallback["counts"]["walls"] == 1, fallback["counts"]
    assert any("recogniser found none" in note for note in (fallback.get("notes") or [])), \
        fallback.get("notes")
