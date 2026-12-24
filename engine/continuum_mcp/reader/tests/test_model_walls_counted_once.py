"""A model's own element is a wall, and it is counted once.

Two failures came out of `ifc43-infra-bridge` on 24 December, both found by reading the walls
list beside the count:

  * the same four IFCWALL elements were counted twice - once as elements, once as the walls the
    face rule paired out of their own outlines - so the file said six walls and holds four. The
    duplicates are now named in `walls_from_model_outlines_not_counted` instead of added.
  * a one-wall model reported `walls: 0` with one wall in the list, because the count kept only
    walls that came from a pair of faces, and an element never does.

The fixture is a Drawing built in the test: a model layer, one closed outline, millimetres.
"""

from pathlib import Path

from continuum_mcp.reader import drawing as drawing_module
from continuum_mcp.reader.plan import recognise


def model(*rects):
    """A drawing of IFC wall outlines: (x, y) corners, 20,000 mm long and 450 mm thick."""
    prims = []
    for index, (x, y) in enumerate(rects, start=1):
        prims.append({"type": "poly", "layer": "IFC/IFCWALL", "handle": f"G{index}",
                      "closed": True,
                      "pts": [(x, y), (x + 20000.0, y), (x + 20000.0, y + 450.0),
                              (x, y + 450.0), (x, y)]})
    return drawing_module.Drawing(
        Path("/tmp/fixture.ifc"), prims, {"IFC/IFCWALL": {"role": "wall"}},
        {"suffix": ".ifc", "insunits": 6, "units": "mm", "scale_mm": 1.0,
         "units_detail": {"unit_unknown": False}}, ["test"])


def test_a_models_wall_is_in_the_count_and_in_the_list():
    out = recognise(model((0.0, 0.0)))
    assert len(out["walls"]) == 1
    assert out["counts"]["walls"] == 1


def test_two_elements_are_two_walls():
    out = recognise(model((0.0, 0.0), (0.0, 2000.0)))
    assert out["counts"]["walls"] == 2
    assert len(out["walls"]) == 2


def test_the_duplicate_count_is_named_even_when_it_is_zero():
    """The number has to be there to be read: a model that doubles nothing says so with a 0."""
    out = recognise(model((0.0, 0.0)))
    assert out["counts"]["walls_from_model_outlines_not_counted"] == 0
