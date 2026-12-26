"""Three sizes, because any two of them alone would lie.

`span_m` is the drawing's box with strays left out, and that is the number reports quote. On its
own it hides a 9.4 km axis marker and a reader concludes the file was cut down to 151 m. On its
own, `span_all_primitives_m` says the building is 9.4 km. Together with `stray_reach_m` the three
say what happened: a 151.43 m drawing, 9,472.73 m of geometry in the file, and 9,397.31 m of it
belonging to one primitive that reaches outside the drawing's own box.

The box is also the header's box, half of it either side of the centre: passing the whole width
made it twice as wide, which quietly kept strays inside and made the drawing look bigger than the
header said.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def meta(drawing_path):
    from continuum_mcp.reader import open_drawing

    return open_drawing(str(drawing_path)).meta


def test_the_three_sizes_are_three_fields(meta):
    assert meta["span_m"] == pytest.approx(151.43, abs=0.01)
    assert meta["span_all_primitives_m"] == pytest.approx(9472.73, abs=0.01)
    assert meta["stray_reach_m"] == pytest.approx(9397.31, abs=0.01)


def test_the_drawing_is_smaller_than_everything_in_it(meta):
    # The relation, not only the three numbers: if span_m ever equalled the all-primitives box
    # again, either the strays stopped being excluded or they were never excluded.
    assert meta["span_m"] < meta["span_all_primitives_m"]
    assert meta["stray_reach_m"] > 9000.0
    assert meta["stray_reach_m"] <= meta["span_all_primitives_m"]


def test_each_stray_is_named_by_handle_type_and_layer(meta):
    strays = meta["extent_outliers"]["furthest"]
    assert meta["strays"] == len(meta["extent_outliers"]["furthest"]) or meta["strays"] == 1
    first = strays[0]
    assert first["handle"] == "BD7D1"
    assert first["type"] and first["layer"]
    # Outside the box, not outside its centre: the drawing's edge is what "outside" means.
    assert first["distance_outside_header_box"] < first["distance_from_header_centre"]


def test_the_primitives_box_is_in_millimetres_whatever_the_file_declared(meta):
    # 26-3 declares metres; the field is named `_mm` and has to be millimetres. It was measured
    # before the unit was applied on the DWG path and after it on the DXF path, so the same field
    # was two different units depending on which reader produced it.
    primitives = meta["extent_of_primitives_mm"]
    assert max(primitives) > 1_000_000.0
    assert meta["span_all_primitives_m"] == pytest.approx(max(primitives) / 1000.0, abs=0.01)
