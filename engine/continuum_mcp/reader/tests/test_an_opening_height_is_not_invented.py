# SPDX-License-Identifier: GPL-3.0-or-later
"""An opening has no head height until something reads one.

A plan is a horizontal cut through a building. It states where an opening is in the wall and how
wide it is; it does not state how tall it is, and it does not state where it starts above the
floor. This reader used to write 2100 for every door, 1200 for every window and 900 for every
window's sill, in the payload and again in the 3D, and nothing on the page said nobody had read
those numbers. Every table, every solid and every export downstream inherited them as measured.

What has to hold now:
  * every opening leaves this reader with `height` None, `height_source` "none" and a named
    reason - never a number nobody read;
  * the payload counts how many openings were cut without a head and without a sill, so the
    silence became a number;
  * the 3D says, in the drawing itself, which openings it cut to the top of the wall because no
    head was read;
  * and the constants cannot come back: a scan of the two modules' code (not their comments)
    finds no 2100, 1200 or 900 literal, so re-adding one turns this test red.
"""
from __future__ import annotations

import ast
from pathlib import Path

import ezdxf
import pytest

from continuum_mcp.reader import build_model
from continuum_mcp.reader import solid

READER = Path(__file__).resolve().parents[1]
INVENTED = (2100.0, 2100, 1200.0, 1200, 900.0, 900)


def _plan_with_a_door_and_a_window(path):
    doc = ezdxf.new("R2000", setup=False)
    msp = doc.modelspace()
    for name in ("WALL", "DOOR", "WINDOW"):
        doc.layers.add(name, color=7)
    msp.add_line((0, 0), (6000, 0), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 200), (6000, 200), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 0), (0, 200), dxfattribs={"layer": "WALL"})
    msp.add_line((6000, 0), (6000, 200), dxfattribs={"layer": "WALL"})
    msp.add_lwpolyline([(1000, 0), (1900, 0), (1900, 200), (1000, 200)], close=True,
                       dxfattribs={"layer": "DOOR"})
    msp.add_lwpolyline([(3000, 0), (4200, 0), (4200, 200), (3000, 200)], close=True,
                       dxfattribs={"layer": "WINDOW"})
    doc.saveas(str(path))
    return str(path)


@pytest.fixture
def model(tmp_path):
    path = _plan_with_a_door_and_a_window(tmp_path / "door_and_window.dxf")
    return build_model(path)


def test_an_opening_leaves_with_no_height_and_no_sill(model):
    openings = model.get("openings") or []
    assert openings, "the generated plan has a door and a window in it"
    for opening in openings:
        assert opening["height"] is None, (opening["id"], opening["height"])
        assert opening["sill"] is None, (opening["id"], opening["sill"])
        assert opening["height_source"] == "none", opening["id"]
        assert opening["sill_source"] == "none", opening["id"]
        assert opening.get("height_reason"), opening["id"]
        assert opening.get("sill_reason"), opening["id"]


def test_the_payload_counts_the_openings_it_could_not_head(model):
    counts = model["counts"]
    assert counts["openings"] == len(model.get("openings") or [])
    assert counts["openings_without_a_head"] == counts["openings"]
    assert counts["openings_with_a_head"] == 0
    assert counts["openings_without_a_sill"] == counts["openings"]


def test_the_3d_cuts_a_headless_opening_to_the_top_and_says_so():
    """A wall with a door of unknown height in it is cut, and the cut is named.

    The door is 900 wide and nobody read where it ends, so the void runs to the top of the wall:
    the wall leaves two pieces, one each side, and no lintel - a lintel would be a head height
    invented as a solid. The same model with a head read does leave a lintel.
    """
    model = {
        "units": "mm",
        "walls": [{"id": "W1", "start": (0.0, 0.0), "end": (6000.0, 0.0), "thickness": 200.0}],
        "openings": [{"id": "D001", "kind": "door", "host": "W1", "station_mm": 1500.0,
                      "width": 900.0, "height": None, "sill": None}],
        "columns": [], "plates": [], "stairs": [], "curved_walls": [],
    }
    cuts: list = []
    faces = solid.solids(model, 3000.0, cuts)
    assert cuts, "a wall with an opening in it is cut"
    assert {c["cut_to"] for c in cuts if "cut_to" in c} == {"wall_top"}
    assert all(c.get("because") for c in cuts)
    walls = [f for f in faces if f[2] == "wall"]
    assert len(walls) == 1, "one wall, one body"
    zs = {round(z, 1) for points, _normal in walls[0][0] for _x, _y, z in points}
    assert zs == {0.0, 3000.0}, zs
    # No piece sits above the opening: with no head read there is no lintel to draw, and no
    # piece starts above the floor, because no sill was read either.
    starts = set()
    for points, _normal in walls[0][0]:
        starts |= {round(z, 1) for _x, _y, z in points}
    assert starts == {0.0, 3000.0}, starts
    svg = solid.view3d_svg(dict(model, wall_height=3000.0), drawing=type("D", (), {"name": "t"})())
    assert "openings whose head nobody read" in svg
    assert "run to the top of the wall" in svg


def _invented_literals(path: Path):
    """Every 2100 / 1200 / 900 in the module's code, with the line it sits on."""
    tree = ast.parse(path.read_text())
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool) and node.value in INVENTED:
            found.append((path.name, node.lineno, node.value))
    return found


def test_no_module_invents_an_opening_height():
    offenders = _invented_literals(READER / "model.py") + _invented_literals(READER / "solid.py")
    assert offenders == [], (
        "an opening height or sill is being invented again: "
        + ", ".join(f"{name}:{line}={value}" for name, line, value in offenders))
