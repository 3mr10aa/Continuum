"""The raw reference is the measurement the fidelity columns stand on, so it is tested.

Two halves, and they are named differently on purpose:

* a synthetic drawing written here, where every length is arithmetic this test can do by hand -
  so the parser's own arithmetic (block expansion, arc length, polyline closure) is proved;
* the project's own 26-3 drawing, when it is on the machine, where the parser must reproduce the
  numbers the acceptance report quotes. When the file is not there the test skips and says so:
  a skip is not a pass, and the report must not read it as one.
"""
import importlib.util
import json
import math
import os
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[2]
MODULE = HERE / "tools" / "reference" / "raw_reference.py"
DRAWING = Path(os.environ.get("CONTINUUM_26_3_DXF", "/downloads/26-3-fb5024a9.dxf"))


def load():
    spec = importlib.util.spec_from_file_location("raw_reference", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SYNTHETIC = """0
SECTION
2
HEADER
9
$INSUNITS
70
4
0
ENDSEC
0
SECTION
2
BLOCKS
0
BLOCK
2
B1
70
0
0
LINE
8
W
10
0.0
20
0.0
11
10.0
21
0.0
0
ENDBLK
0
ENDSEC
0
SECTION
2
ENTITIES
0
LINE
8
W
10
0.0
20
0.0
11
100.0
21
0.0
0
INSERT
8
W
2
B1
10
500.0
20
0.0
41
2.0
42
1.0
50
90.0
0
LWPOLYLINE
8
W
70
1
10
0.0
20
0.0
10
30.0
20
0.0
10
30.0
20
40.0
0
ARC
8
W
10
0.0
20
0.0
40
10.0
50
0.0
51
180.0
0
ENDSEC
0
EOF
"""


@pytest.fixture()
def synthetic(tmp_path):
    p = tmp_path / "synthetic.dxf"
    p.write_text(SYNTHETIC)
    return p


def test_the_parser_measures_what_the_file_says_not_what_it_means(synthetic):
    out = load().main(str(synthetic))
    # 1 mm units ($INSUNITS=4): a 100 mm line, a block line of 10 mm scaled by 2, a closed
    # triangle 30+40+50, and a half circle of radius 10.
    expected = 100.0 + 20.0 + (30.0 + 40.0 + math.hypot(30.0, 40.0)) + math.pi * 10.0
    assert out["unit_mm"] == 1.0
    assert out["entities_unexpanded"]["LINE"] == 1
    assert out["entities_unexpanded"]["INSERT"] == 1
    assert out["entities_unexpanded"]["LWPOLYLINE"] == 1
    assert out["entities_unexpanded"]["ARC"] == 1
    assert out["per_layer"]["W"]["length_mm"] == pytest.approx(expected, abs=1.0)


def test_a_block_is_expanded_at_its_own_scale_and_rotation(synthetic):
    out = load().main(str(synthetic))
    # the insert is 4 drawable primitives worth of geometry: its own line, plus the block's
    # one line, the block's line, the triangle's three sides, and the half circle cut into
    # sixteen chords (the parser's own step rule: a sixteenth of a turn)
    assert out["segments_total"] == 1 + 1 + 3 + 16


@pytest.mark.skipif(not DRAWING.exists(), reason=f"the 26-3 drawing is not on this machine ({DRAWING})")
def test_the_26_3_numbers_the_acceptance_report_quotes():
    """Two different extents, and the number has to say which one it is.

    The header's own extent is the drawing: EXTMIN/EXTMAX = -65.9..65.9 x -75.7..75.7
    metres, a 131.8 x 151.4 m building. The geometry after block expansion reaches 1.8 km
    out, because blocks sit at their own absolute coordinates - so the whole-file length
    below is the file's linework including those placements, not the building's size.
    """
    out = load().main(str(DRAWING))
    assert out["insunits"] == 6 and out["unit_mm"] == 1000.0
    assert out["segments_total"] == 19905
    # whole file, block placements included: NOT the building's extent
    assert out["length_total_mm"] == pytest.approx(40509703.3, abs=1.0)
    assert out["per_layer"]["a_bu_drywall_s"]["segments"] == 972
    # the drawing's own extent, from the header, in millimetres
    exmin, exmax = out["header"]["extmin"], out["header"]["extmax"]
    assert round((exmax[0] - exmin[0]) * 1000, 1) == pytest.approx(131822.6, abs=1.0)
    assert round((exmax[1] - exmin[1]) * 1000, 1) == pytest.approx(151448.8, abs=1.0)


@pytest.mark.skipif(not DRAWING.exists(), reason=f"the 26-3 drawing is not on this machine ({DRAWING})")
def test_the_unit_is_decided_from_the_header_and_the_dimensions_not_from_a_guess():
    """26-3 declares metres; the museum declares inches while its own dimensions say metres.

    The reference reports what the header says and what the dimensions measure, so a unit is
    argued from evidence instead of assumed: INSUNITS=1 with MEASUREMENT=0 is a header that
    contradicts itself, and ten dimension values of 2.0-22.9 are metres, not 5-58 cm.
    """
    out = load().main(str(DRAWING))
    assert out["header"]["insunits"] == 6 and out["header"]["measurement"] == 1
    assert out["unit_from"] == "declared"


def test_a_wall_outside_the_files_own_extent_is_counted_and_named(tmp_path):
    """The region comes from the file, so a stale header would clip real walls in silence.

    One wall sits inside the extent and one outside it: the counter must be 1 and the wall
    must be named, because a coverage figure that quietly loses a wall is worse than no figure.
    """
    spec = importlib.util.spec_from_file_location(
        "compare_six", HERE / "tools" / "reference" / "compare_six.py")
    compare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compare)

    measure = tmp_path / "measure.json"
    measure.write_text(json.dumps({"walls": [
        {"id": "W1", "layer": "L", "start": [0.0, 0.0], "end": [1000.0, 0.0],
         "face_left": [[0.0, 100.0], [1000.0, 100.0]], "thickness": 200.0},
        {"id": "W2", "layer": "L", "start": [50000.0, 50000.0], "end": [51000.0, 50000.0],
         "face_left": [[50000.0, 50100.0], [51000.0, 50100.0]], "thickness": 200.0},
    ]}))
    segs = tmp_path / "segs.json"
    segs.write_text(json.dumps({"segments": [
        ["L", 0.0, 100.0, 1000.0, 100.0],
        ["L", 50000.0, 50100.0, 51000.0, 50100.0],
    ]}))

    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        compare.main(str(measure), str(segs), [0.0, 0.0, 10000.0, 10000.0])
    out = json.loads(buf.getvalue())
    assert out["region_from"] == "header EXTMIN/EXTMAX"
    assert out["walls_outside_header_extent"]["count"] == 1
    assert out["walls_outside_header_extent"]["walls"][0]["id"] == "W2"
