# SPDX-License-Identifier: GPL-3.0-or-later
"""The size on the page is a number a person can believe.

`extent_units` is measured from primitives that are already in millimetres, and it used to be
printed as if it were the drawing's own units: the same file read as "58700 units across" and
"58700 m". A person sees 58,700 metres and knows the application is wrong, whatever the drawing
is - the number itself is the defect.

So the invariants are held here, not in prose: the extent in the file's units times the scale it
was applied with is the extent in millimetres, the two readings differ by exactly a thousand, and
nothing a real drawing produces is kilometres across.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.core_geometry import read_drawing  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "continuum_mcp/programs/autodesk/examples"


def _read(tmp_path: Path, header: list[str], extent_units: float) -> dict:
    lines = ["0", "SECTION", "2", "HEADER"] + header + ["0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for index in range(7):
        y = index * 4.0
        lines += ["0", "LINE", "8", "A-WALL", "10", "0", "20", f"{y:g}",
                  "11", f"{extent_units:g}", "21", f"{y:g}"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    path = tmp_path / "plan.dxf"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return read_drawing(str(path))


def _numbers(read: dict) -> dict:
    detail = read.get("units_detail") or {}
    return {"extent_units": detail.get("extent_units"), "scale": detail.get("scale_to_mm"),
            "extent_mm": detail.get("extent_mm"),
            "as_mm": detail.get("size_as_millimetres_m"), "as_m": detail.get("size_as_metres_m")}


def test_the_extent_is_the_files_own_units_and_the_scale_says_so(tmp_path):
    numbers = _numbers(_read(tmp_path, [], 58.7))
    assert numbers["extent_units"] and numbers["scale"], numbers
    # Units times the scale is the measurement in millimetres, to the rounding the page does.
    assert numbers["extent_units"] * numbers["scale"] == pytest.approx(numbers["extent_mm"], rel=0.01), numbers
    # The two readings of the same extent differ by exactly a thousand, and by nothing else.
    assert numbers["as_m"] == pytest.approx(numbers["as_mm"] * 1000.0, rel=0.01), numbers
    assert numbers["as_m"] == pytest.approx(numbers["extent_units"], rel=0.01), numbers


def test_a_declared_drawing_prints_a_size_a_person_can_believe(tmp_path):
    # The defect: a 58.7 m plan was printed as "58700 units across" and the same 58700 as
    # metres. The size a person reads is extent_mm, and for a building it is metres, not
    # kilometres; the two hypothetical readings stay a thousand apart and are labelled as such.
    numbers = _numbers(_read(tmp_path, ["9", "$INSUNITS", "70", "6"], 58.7))
    assert numbers["extent_units"] == pytest.approx(58.7, rel=0.01), numbers
    assert numbers["extent_mm"] / 1000.0 < 5000.0, numbers
    assert numbers["as_m"] == pytest.approx(58.7, rel=0.01), numbers
    assert numbers["as_mm"] == pytest.approx(0.0587, rel=0.01), numbers


@pytest.mark.parametrize("name", sorted(p.name for p in FIXTURES.glob("*.dxf")))
def test_every_example_drawing_states_a_plausible_size(name):
    numbers = _numbers(read_drawing(str(FIXTURES / name)))
    if not numbers["extent_units"]:
        pytest.skip(f"{name} declares its units and carries no derived extent")
    assert numbers["extent_mm"] / 1000.0 < 5000.0, (name, numbers)
    assert numbers["extent_units"] * numbers["scale"] == pytest.approx(numbers["extent_mm"], rel=0.01), (name, numbers)
