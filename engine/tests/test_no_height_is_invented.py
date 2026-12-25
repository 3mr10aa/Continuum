"""A height nobody read is not a height.

A plan drawing does not carry a storey height, and the reader used to put 3,000 mm into every
wall, every column and every plate. Every consumer that read `wall["height"]` took it as
measured, so a number nobody measured travelled as far as the numbers that were. `None` says
"not read", and `height_source` says where a number came from when there is one.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from continuum_mcp.core_geometry import read_drawing
from continuum_mcp.reader import solid

CANONICAL = Path(os.environ.get("CONTINUUM_CANONICAL_DWG", "/downloads/26-3.dwg"))
NEEDS = pytest.mark.skipif(
    not CANONICAL.exists(), reason=f"no drawing at {CANONICAL}: set CONTINUUM_CANONICAL_DWG")
NEEDS_CONVERTER = pytest.mark.skipif(
    not (os.environ.get("DWG2DXF") or shutil.which("dwg2dxf")),
    reason="no dwg2dxf on this machine: set DWG2DXF to the converter's path")


@NEEDS
@NEEDS_CONVERTER
def test_a_wall_read_from_a_plan_has_no_height():
    model = read_drawing(str(CANONICAL))["model"]
    heights = {wall.get("height") for wall in model["walls"]}
    assert heights == {None}, sorted(h for h in heights if h is not None)[:5]
    sources = {wall.get("height_source") for wall in model["walls"]}
    assert sources == {"none"}, sources
    # And the model itself says it: a caller that reads one number instead of 220 gets the same
    # answer as a caller that reads every wall.
    assert model.get("wall_height") is None, model.get("wall_height")
    assert model.get("wall_height_source") == "none", model.get("wall_height_source")
    # The invented 3,000 must not be on any element of any kind, not only on the walls.
    for kind in ("walls", "columns", "plates", "piers"):
        for element in model.get(kind) or []:
            assert element.get("height") != 3000.0, (kind, element.get("id"))


@NEEDS
@NEEDS_CONVERTER
def test_a_height_a_person_declares_is_used_and_named():
    model = read_drawing(str(CANONICAL), wall_height=4000.0)["model"]
    heights = {wall.get("height") for wall in model["walls"]}
    assert heights == {4000.0}, heights
    sources = {wall.get("height_source") for wall in model["walls"]}
    assert sources == {"declared"}, sources
    assert model.get("wall_height") == 4000.0
    assert model.get("wall_height_source") == "declared"


@NEEDS
@NEEDS_CONVERTER
def test_a_solid_without_a_height_is_refused_by_name_not_built_at_3000():
    model = read_drawing(str(CANONICAL))["model"]
    with pytest.raises(solid.NoWallHeight):
        solid.solids(model)
    # And with a height it builds: the refusal is about the missing number, not about the model.
    built = solid.solids(model, wall_height=3000.0)
    assert built, "a model with a declared height must still build"


def test_the_solid_endpoint_refuses_a_body_with_no_top():
    """`z1` had a default of 3,000 mm, so a ring with no height came back three metres tall."""
    from continuum_mcp.http_api import ApiApp

    app = ApiApp.__new__(ApiApp)     # the method reads nothing off the instance
    with pytest.raises(ValueError) as refused:
        app.solid({"points": [[0, 0], [1000, 0], [1000, 1000]]})
    assert "SOLID_NEEDS_A_HEIGHT" in str(refused.value), str(refused.value)


def test_the_autodesk_pipeline_declares_no_height_unless_a_caller_does(tmp_path):
    """`geometry_to_model` had 3,000 mm in its signature, so every wall of every model it built
    was three metres tall with nothing on the record saying where the number came from."""
    import inspect

    from continuum_mcp.programs.autodesk.tools import server as autodesk_server

    default = inspect.signature(autodesk_server.geometry_to_model).parameters["wall_height"].default
    assert default is None, default
    for name in ("pipeline_dwg_to_revit", "pipeline_dxf_roundtrip"):
        default = inspect.signature(getattr(autodesk_server, name)).parameters["wall_height"].default
        assert default is None, (name, default)
