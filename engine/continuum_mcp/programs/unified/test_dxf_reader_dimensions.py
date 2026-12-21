"""DIMENSION, HATCH, LEADER and SOLID must be read, not counted as unreadable.

Measured defect, 21 December 2026: on a real architectural plan 82 records went into `unsupported`
(63 DIMENSION, 13 HATCH, 6 LEADER) and on an apartment plan another 54 (30 DIMENSION, 24 HATCH). A
real plot lost its dimensions and came out frozen.

Every count here is taken twice: once from the reader, once by counting the raw `0`-code records in
the ENTITIES section of the same bytes, so a parser that quietly drops half of them cannot pass.

The drawing is built by this file, so the test runs anywhere. Where the two real plans from the
defect report are present, a further test checks the exact numbers from that report; where they are
not, that test is skipped and says so rather than failing.
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dxf_reader as R  # noqa: E402

REAL_PLANS = ("/downloads/floorplan.dxf", "/downloads/apartment_2plus1_MIT.dxf")

PASSED, FAILED, SKIPPED = [], [], []


def check(name, fn):
    try:
        fn()
    except unittest.SkipTest as why:
        SKIPPED.append((name, str(why)))
    except AssertionError as error:
        FAILED.append((name, str(error)))
    except Exception as error:  # noqa: BLE001
        FAILED.append((name, "%s: %s" % (type(error).__name__, error)))
    else:
        PASSED.append(name)


def record(kind, layer, handle, codes):
    lines = ["0", kind, "8", layer, "5", handle]
    for code, value in codes:
        lines += [str(code), str(value)]
    return lines


def build_drawing(dimensions=7, hatches=3, leaders=2, solids=2):
    """A drawing holding all four kinds, with the counts stated by the caller."""
    lines = ["0", "SECTION", "2", "ENTITIES"]
    lines += record("LINE", "A-WALL", "L1", [(10, 0), (20, 0), (11, 10), (21, 0)])
    for i in range(dimensions):
        lines += record("DIMENSION", "A-DIMS", "D%d" % i,
                        [(70, 32), (10, 100 + i), (20, 50), (13, 100 + i), (23, 0),
                         (14, 200 + i), (24, 0), (42, 100.0 + i), (1, "<>"), (3, "ARCH"),
                         (2, "*D%d" % i)])
    for i in range(leaders):
        lines += record("LEADER", "A-NOTE", "N%d" % i,
                        [(76, 3), (10, 1), (20, 1 + i), (10, 5), (20, 5 + i), (10, 9), (20, 5 + i)])
    for i in range(hatches):
        # polyline boundary form: 91 paths, 92 path flag 2, 72/73 flags, 93 vertices, then points
        lines += record("HATCH", "A-FILL", "H%d" % i,
                        [(2, "ANSI31"), (70, 0), (91, 1), (92, 2), (72, 0), (73, 1), (93, 3),
                         (10, 0), (20, i), (10, 10), (20, i), (10, 10), (20, 10 + i)])
    # one hatch in the edge form: 92 path flag 0, 93 edge count, 72 edge type 1 = line
    lines += record("HATCH", "A-FILL", "HX",
                    [(2, "SOLID"), (70, 1), (91, 1), (92, 0), (93, 2),
                     (72, 1), (10, 0), (20, 0), (11, 10), (21, 0),
                     (72, 1), (10, 10), (20, 0), (11, 10), (21, 10)])
    for i in range(solids):
        lines += record("SOLID", "A-SOLID", "S%d" % i,
                        [(10, 0), (20, 0), (11, 10), (21, 0), (12, 10), (22, 10), (13, 0), (23, 10)])
    lines += record("SOLID", "A-SOLID", "ST", [(10, 0), (20, 0), (11, 5), (21, 0), (12, 5), (22, 5), (13, 5), (23, 5)])
    lines += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(lines) + "\n"


def write(text):
    handle = tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False)
    handle.write(text)
    handle.close()
    return handle.name


def raw_counts(path):
    """Count entity records in the ENTITIES section, straight from the file."""
    text = open(path, encoding="utf-8", errors="replace").read().splitlines()
    counts, in_entities = {}, False
    for i in range(0, len(text) - 1, 2):
        code, value = text[i].strip(), text[i + 1].strip()
        if code == "0" and value == "SECTION":
            in_entities = text[i + 3].strip() == "ENTITIES" if i + 3 < len(text) else False
        elif code == "0" and value == "ENDSEC":
            in_entities = False
        elif code == "0" and in_entities:
            counts[value] = counts.get(value, 0) + 1
    return counts


def test_a_built_drawing_reads_all_four_kinds():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
        raw = raw_counts(path)
    finally:
        os.unlink(path)
    assert drawing["unsupported"] == {}, drawing["unsupported"]
    types = R.summarize(drawing)["types"]
    for kind, key in (("DIMENSION", "dimension"), ("HATCH", "hatch"), ("LEADER", "leader"),
                      ("SOLID", "solid")):
        assert types.get(key, 0) == raw.get(kind, 0), (kind, types.get(key), raw.get(kind))
    assert types["dimension"] == 7 and types["hatch"] == 4 and types["leader"] == 2, types
    assert types["solid"] == 3, types


def test_every_read_annotation_carries_points_and_a_layer():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    for entity in drawing["entities"]:
        if entity["type"] not in ("dimension", "hatch", "leader", "solid"):
            continue
        assert entity["pts"], (entity["type"], "no points")
        for x, y in entity["pts"]:
            assert math.isfinite(x) and math.isfinite(y), (entity["type"], x, y)
        assert entity["layer"] != "", (entity["type"], "no layer")


def test_dimension_measurement_and_points_are_exact():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    dims = sorted((e for e in drawing["entities"] if e["type"] == "dimension"),
                  key=lambda e: e["handle"])
    assert len(dims) == 7, len(dims)
    assert [d["measurement"] for d in dims] == [100.0 + i for i in range(7)], [d["measurement"] for d in dims]
    assert dims[0]["pts"][0] == (100.0, 50.0), dims[0]["pts"]
    assert dims[0]["style"] == "ARCH" and dims[0]["block"] == "*D0", dims[0]


def test_leader_vertices_are_cut_to_the_stated_count():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    leaders = [e for e in drawing["entities"] if e["type"] == "leader"]
    assert len(leaders) == 2, len(leaders)
    assert all(len(lead["pts"]) == 3 for lead in leaders), [len(l["pts"]) for l in leaders]


def test_both_hatch_boundary_forms_are_read():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    hatches = [e for e in drawing["entities"] if e["type"] == "hatch"]
    assert len(hatches) == 4, len(hatches)
    polyline_form = [h for h in hatches if h["pattern"] == "ANSI31"]
    edge_form = [h for h in hatches if h["pattern"] == "SOLID"]
    assert len(polyline_form) == 3 and len(edge_form) == 1, (len(polyline_form), len(edge_form))
    assert all(len(h["pts"]) == 3 for h in polyline_form), [len(h["pts"]) for h in polyline_form]
    assert len(edge_form[0]["pts"]) >= 4, edge_form[0]["pts"]


def test_solid_corner_order_and_the_three_corner_form():
    path = write(build_drawing())
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    solids = [e for e in drawing["entities"] if e["type"] == "solid"]
    quad = [s for s in solids if s["handle"] == "S0"][0]
    # the DXF corner order is p1, p2, p3, p4 and the drawn order is p1-p2-p4-p3
    assert quad["pts"] == [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0), (10.0, 10.0)], quad["pts"]
    triangle = [s for s in solids if s["handle"] == "ST"][0]
    assert len(triangle["pts"]) == 3, triangle["pts"]


def test_a_point_is_read_as_the_place_it_is():
    # The reader's own list names POINT among the records it hands over, so it must be read:
    # a point is a place, and its position is the whole of it. It used to fall through to
    # "unsupported" while the comment above said otherwise, and a comment that says one thing
    # while the code does another is worse than either.
    path = write("0\nSECTION\n2\nENTITIES\n0\nPOINT\n8\nX\n5\n1\n10\n7\n20\n9\n"
                 "0\nLINE\n8\nX\n5\n2\n10\n0\n20\n0\n11\n1\n21\n1\n0\nENDSEC\n0\nEOF\n")
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    assert drawing["unsupported"] == {}, drawing["unsupported"]
    points = [e for e in drawing["entities"] if e["type"] == "point"]
    assert len(points) == 1, [e["type"] for e in drawing["entities"]]
    assert len(points[0]["pts"]) == 1, points[0]["pts"]
    x, y = points[0]["pts"][0]
    assert abs(x - 7.0) < 1e-9 and abs(y - 9.0) < 1e-9, (x, y)
    assert points[0]["layer"] == "X", points[0]["layer"]


def test_the_two_plans_from_the_defect_report_if_present():
    missing = [p for p in REAL_PLANS if not os.path.exists(p)]
    if missing:
        raise unittest.SkipTest("not on this machine: %s"
                                % ", ".join(os.path.basename(p) for p in missing))
    expected = {"/downloads/floorplan.dxf": {"DIMENSION": 63, "HATCH": 13, "LEADER": 6},
                "/downloads/apartment_2plus1_MIT.dxf": {"DIMENSION": 30, "HATCH": 24}}
    for path, counts in expected.items():
        drawing = R.read_dxf(path)
        assert drawing["unsupported"] == {}, (path, drawing["unsupported"])
        raw = raw_counts(path)
        types = R.summarize(drawing)["types"]
        for kind, count in counts.items():
            assert raw.get(kind) == count, (path, kind, raw.get(kind), count)
            assert types.get(kind.lower(), 0) == count, (path, kind, types.get(kind.lower()), count)


def main():
    for name, fn in sorted((n, f) for n, f in globals().items() if n.startswith("test_")):
        check(name, fn)
    for name in PASSED:
        print("PASS %s" % name)
    for name, why in SKIPPED:
        print("SKIP %s: %s" % (name, why))
    for name, why in FAILED:
        print("FAIL %s: %s" % (name, why))
    print("\n%d passed, %d skipped, %d failed" % (len(PASSED), len(SKIPPED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
