"""The file's own geometry decides the unit, and the header is evidence, not an order.

Two real drawings, because a rule that only ever sees a file whose header agrees with its
geometry has never been tested:

  * 26-3 declares metres ($INSUNITS 6) and is drawn in millimetres. The wall evidence picks
    1,000 mm per unit - 197 walls at 200 mm against 126 at 457 mm - and the header agrees.
  * museum-1 declares inches ($INSUNITS 1) over geometry drawn in metres. The evidence finds
    no unit that makes walls at all (`choice_reason: no_unit_makes_walls`), and the reading
    still carries `scale_mm: 25.4` - the header's number, applied because nothing else was
    chosen. That is the defect this test names: a declaration is not a measurement.

The second assertion was written red and stayed red until the reading stopped falling back to
the header when its own evidence had rejected every unit. It is kept as the case that proves
the rule: a test that only covers the file where the header happens to be right is the test
that let the inches-over-metres defect through.
"""
import os

import pytest

from continuum_mcp.reader import open_drawing

DWG = "/downloads/26-3.dwg"
DXF = "/downloads/museum-1-ascii-81b8247a.dxf"


def _meta(path):
    if not os.path.exists(path):
        pytest.skip(f"{path} is not in this environment")
    return open_drawing(path).meta


def test_a_header_that_agrees_with_the_geometry_keeps_its_unit():
    meta = _meta(DWG)
    detail = meta["units_detail"]
    assert meta["insunits"] == 6, meta["insunits"]
    assert detail["declared_mm"] == 1000.0, detail["declared_mm"]
    assert detail["chosen"] == 1000.0, detail["chosen"]
    assert meta["scale_mm"] == 1000.0, meta["scale_mm"]
    assert "200 mm" in detail["choice_reason"], detail["choice_reason"]


def test_a_header_that_its_own_evidence_rejected_is_not_applied():
    meta = _meta(DXF)
    detail = meta["units_detail"]
    assert meta["insunits"] == 1, meta["insunits"]
    # The evidence rejected every unit: no unit produces walls on this drawing.
    assert detail["chosen"] is None, detail["chosen"]
    assert detail["choice_reason"] == "no_unit_makes_walls", detail["choice_reason"]
    # No unit was chosen, so none is applied: the header's 25.4 is not a measurement.
    assert detail["unresolved"] is True, detail["unresolved"]
    assert detail["unit_unresolved_reason"] == "no_unit_makes_walls", detail
    assert meta["scale_mm"] is None, meta["scale_mm"]
    # And the candidates it tried are in the payload with what each one produced.
    tried = {c["mm_per_unit"] for c in detail["unit_candidates"]}
    assert {1.0, 10.0, 25.4, 304.8, 1000.0} <= tried, tried
