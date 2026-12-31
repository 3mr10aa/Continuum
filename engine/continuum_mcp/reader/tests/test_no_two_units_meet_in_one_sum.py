"""No two units meet in one sum.

Three times in one night the same family of defect came back in three different paths:

1. the file's geometry is in metres and its dimension values are in millimetres (19.77 against 200);
2. `scale_mm = 1000` was applied to a file whose coordinates were already in millimetres, inflating
   every fill area by 10^6 and reading 26 plates where the drawing has 20;
3. the header's box (metres) was compared with the primitives' box (millimetres), so 11,021 of
   11,029 primitives read as lying outside a box they were inside.

A rule written in one place was broken in three, so the rule is asserted here as behaviour rather
than described: the conversion happens once, and each of the three incidents is a number that must
not come back.
"""

import re
from pathlib import Path

import pytest

READER = Path(__file__).resolve().parents[2]


def test_the_unit_is_converted_in_one_place():
    """Only drawing.py converts a coordinate; nothing else multiplies by a unit factor."""
    offenders = []
    for path in sorted(READER.rglob("*.py")):
        if "tests" in path.parts or path.name in ("drawing.py", "dxf_reader.py"):
            continue
        text = path.read_text(errors="ignore")
        for number, line in enumerate(text.splitlines(), 1):
            if re.search(r"\*\s*scale_mm|\*=\s*scale_mm|\*\s*factor_to_mm", line):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == [], "a second place converts the unit: " + "; ".join(offenders)
    # And the one place does it: the coordinate loop in the DXF walk multiplies by the factor.
    walk = (READER / "programs" / "unified" / "dxf_reader.py").read_text(errors="ignore")
    assert 'e["pts"] = [(p[0] * factor, p[1] * factor) for p in e["pts"]]' in walk


@pytest.mark.needs_drawing("26-3")
def test_the_header_and_the_primitives_are_compared_in_one_unit(drawing_path):
    """11,021 of 11,029 read as outside the box when the two boxes were in different units."""
    from continuum_mcp.reader import open_drawing

    meta = open_drawing(str(drawing_path)).meta
    outliers = meta["extent_outliers"]
    assert outliers["count"] == 1
    # 10,681: the count of primitives, after the attribute decision of 31 December removed the
    # 228 attribute texts that were drawn twice and the 120 field templates drawn beside them
    # (11,029 - 228 - 120). The docstring above still says 11,029 because that is the number the
    # unit defect was found with; this is the number the file has now.
    assert outliers["of_primitives"] == 10681
    # The one that is outside is 9.4 km away, and it is named.
    assert outliers["furthest"][0]["handle"] == "BD7D1"
    assert max(meta["extent_of_the_drawing_mm"]) < 200_000.0


@pytest.mark.needs_drawing("26-3")
def test_a_fill_area_is_not_inflated_by_the_unit(drawing_path):
    """The area of a fill is in the file's own units squared, and the plates are 20, not 26."""
    from continuum_mcp.reader.drawing import open_drawing
    from continuum_mcp.reader.model import build_model
    from continuum_mcp.reader.plan import _concrete_areas

    model = build_model(str(drawing_path))
    assert model["counts"]["plates"] == 20
    areas = _concrete_areas(open_drawing(str(drawing_path)))
    total = sum(area["area_exact"] for area in areas)
    # 997 in the drawing's units squared. A factor applied twice read this as 10^6 times more.
    assert total == pytest.approx(997.0075, abs=1e-3)
    assert max(total, 1.0) < 100_000.0
