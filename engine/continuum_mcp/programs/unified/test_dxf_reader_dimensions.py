"""DIMENSION, HATCH and LEADER must be read, not counted as unreadable.

Measured defect, 21 December 2026: `floorplan.dxf` put 82 records into `unsupported` (63 DIMENSION,
13 HATCH, 6 LEADER) and `apartment_2plus1_MIT.dxf` another 54 (30 DIMENSION, 24 HATCH). Architectural
drawings are full of these three, so a real plot lost its dimensions and came out frozen.

Every count below is taken twice: once from the reader, once by counting the raw records in the file's
ENTITIES section, so a parser that quietly drops half of them cannot pass.
"""
from __future__ import annotations

import math
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dxf_reader as R  # noqa: E402

FLOORPLAN = "/downloads/floorplan.dxf"
APARTMENT = "/downloads/apartment_2plus1_MIT.dxf"

PASSED, FAILED = [], []


def check(name, fn):
    try:
        fn()
    except AssertionError as error:
        FAILED.append((name, str(error)))
    except Exception as error:  # noqa: BLE001
        FAILED.append((name, "%s: %s" % (type(error).__name__, error)))
    else:
        PASSED.append(name)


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


def test_floorplan_reads_all_three_kinds():
    drawing = R.read_dxf(FLOORPLAN)
    summary = R.summarize(drawing)
    assert summary["unsupported"] == {}, summary["unsupported"]
    raw = raw_counts(FLOORPLAN)
    for kind, key in (("DIMENSION", "dimension"), ("HATCH", "hatch"), ("LEADER", "leader")):
        assert summary["types"].get(key, 0) == raw.get(kind, 0), (kind, summary["types"].get(key), raw.get(kind))


def test_solid_is_read_as_a_filled_polygon():
    body = "0\nSECTION\n2\nENTITIES\n0\nSOLID\n8\nA-FILL\n5\n1\n10\n0\n20\n0\n11\n10\n21\n0\n12\n10\n22\n10\n13\n0\n23\n10\n0\nENDSEC\n0\nEOF\n"
    with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as handle:
        handle.write(body)
        path = handle.name
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    assert drawing["unsupported"] == {}, drawing["unsupported"]
    solid = [e for e in drawing["entities"] if e["type"] == "solid"][0]
    # the DXF corner order is p1, p2, p3, p4 and the drawn order is p1-p2-p4-p3
    assert solid["pts"] == [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0), (10.0, 10.0)], solid["pts"]
    assert solid["closed"] is True


def test_apartment_reads_dimensions_and_hatches():
    drawing = R.read_dxf(APARTMENT)
    summary = R.summarize(drawing)
    assert summary["unsupported"] == {}, summary["unsupported"]
    raw = raw_counts(APARTMENT)
    assert summary["types"].get("dimension", 0) == raw.get("DIMENSION", 0), summary["types"]
    assert summary["types"].get("hatch", 0) == raw.get("HATCH", 0), summary["types"]


def test_every_read_entity_carries_points_and_a_layer():
    for path in (FLOORPLAN, APARTMENT):
        drawing = R.read_dxf(path)
        for entity in drawing["entities"]:
            if entity["type"] not in ("dimension", "hatch", "leader"):
                continue
            assert entity["pts"], (path, entity["type"], "no points")
            for x, y in entity["pts"]:
                assert math.isfinite(x) and math.isfinite(y), (path, entity["type"], x, y)
            assert entity["layer"] != "", (path, entity["type"], "no layer")


def test_dimension_measurements_are_read_where_the_file_states_them():
    floorplan = R.read_dxf(FLOORPLAN)
    dims = [e for e in floorplan["entities"] if e["type"] == "dimension"]
    stated = [e for e in dims if e.get("measurement") is not None]
    assert len(stated) == len(dims), (len(stated), len(dims))
    assert all(e["measurement"] > 0 for e in stated), [e["measurement"] for e in stated][:5]


def test_a_small_handwritten_drawing_round_trips():
    body = """0
SECTION
2
ENTITIES
0
DIMENSION
8
A-DIMS
5
1A
70
32
10
10.0
20
20.0
13
0.0
23
0.0
14
30.0
24
0.0
42
30.0
1
<>
3
ARCH
2
*D1
0
LEADER
8
A-NOTE
5
1B
76
3
10
1.0
20
1.0
10
5.0
20
5.0
10
9.0
20
5.0
0
HATCH
8
A-FILL
5
1C
2
ANSI31
70
0
91
1
92
2
72
0
73
1
93
3
10
0.0
20
0.0
10
10.0
20
0.0
10
10.0
20
10.0
0
ENDSEC
0
EOF
"""
    with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as handle:
        handle.write(body)
        path = handle.name
    try:
        drawing = R.read_dxf(path)
    finally:
        os.unlink(path)
    assert drawing["unsupported"] == {}, drawing["unsupported"]
    types = {e["type"]: e for e in drawing["entities"]}
    assert set(types) == {"dimension", "leader", "hatch"}, set(types)
    assert types["dimension"]["measurement"] == 30.0, types["dimension"]["measurement"]
    assert types["dimension"]["pts"][:2] == [(10.0, 20.0), (0.0, 0.0)], types["dimension"]["pts"]
    assert len(types["leader"]["pts"]) == 3, types["leader"]["pts"]
    assert types["hatch"]["pattern"] == "ANSI31", types["hatch"]["pattern"]
    assert len(types["hatch"]["pts"]) == 3, types["hatch"]["pts"]


def test_what_is_still_unsupported_is_still_named():
    # POINT is not handled and must keep appearing by name and count, never vanish.
    body = "0\nSECTION\n2\nENTITIES\n0\nPOINT\n8\nX\n5\n1\n10\n0\n20\n0\n11\n1\n21\n0\n12\n1\n22\n1\n13\n0\n23\n1\n0\nENDSEC\n0\nEOF\n"
    with tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False) as handle:
        handle.write(body)
        path = handle.name
    try:
        drawing = R.read_dxf(path)
    except R.DxfError:
        return  # a file with no readable entity is refused, which is also correct
    finally:
        os.unlink(path)
    assert drawing["unsupported"].get("POINT") == 1, drawing["unsupported"]


def main():
    for name, fn in sorted((n, f) for n, f in globals().items() if n.startswith("test_")):
        check(name, fn)
    for name in PASSED:
        print("PASS %s" % name)
    for name, why in FAILED:
        print("FAIL %s: %s" % (name, why))
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
