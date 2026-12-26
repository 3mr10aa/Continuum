"""One unit inside, stated three ways, and the dimension agrees with the distance it measures.

26-3 declares metres ($INSUNITS 6) and every one of its 560 dimensions states a value 1000 times
the distance between its own two points: the file's own numbers disagree about its unit. That is a
conflict to record, not to smooth over - so the reading states what the file declared, what it was
read as, and the factor between them, as three fields.

The test that holds the conversion is the one Main asked for: a dimension's stated value and the
distance between its own definition points are the same number once the factor is applied. Without
the conversion they are 8,400 and 8.4.
"""

import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def test_the_unit_is_stated_three_ways(drawing_path):
    from continuum_mcp.reader import open_drawing

    unit = open_drawing(str(drawing_path)).meta["unit"]
    # Three units with three names, and the raw declaration kept beside them. `declared` and
    # `effective` were the old shape: `effective` was read by two people as two different things
    # (the unit resolved from the geometry, and the unit written out), so `3fec970` split it into
    # `resolved_input_unit` and `output_unit` and renamed `declared` to `declared_input_unit`,
    # keeping the file's own numbers under `declared_raw`. This test was written against the old
    # shape and kept failing after that change; it states the same thing in the new names.
    assert unit["declared_raw"]["insunits"] == 6
    assert unit["declared_raw"]["measurement"] == 1
    assert unit["declared_raw"]["source"] in ("dxf_header", "converter")
    assert unit["declared_input_unit"] == "m"
    assert unit["resolved_input_unit"] == "m"
    assert unit["output_unit"] == "mm"
    assert unit["factor_to_mm"] == 1000.0


def test_a_dimension_states_the_distance_it_measures(drawing_path):
    """560 of 560: value / distance between the definition points == the file's own factor."""
    from continuum_mcp.programs.unified.dxf_reader import _records
    from continuum_mcp.reader import open_drawing

    unit = open_drawing(str(drawing_path)).meta["unit"]
    # The factor is derived here from what the file declares, not read back from the field the
    # conversion uses: a test that takes its expectation from its subject passes when the subject
    # is removed. $INSUNITS 6 is metres, and this reading converts to millimetres.
    assert unit["declared_raw"]["insunits"] == 6
    factor = 1000.0
    assert unit["factor_to_mm"] == factor
    records = [r for r in _records(drawing_path.read_text(errors="ignore"))
               if r.kind == "DIMENSION"]
    assert len(records) == 560
    checked, disagreeing = 0, []
    for record in records:
        value = record.num(42)
        a = (record.num(13), record.num(23))
        b = (record.num(14), record.num(24))
        if value is None or None in a + b:
            disagreeing.append((record.first(5, ""), "no value or no points"))
            continue
        distance = math.hypot(a[0] - b[0], a[1] - b[1])
        if distance == 0:
            disagreeing.append((record.first(5, ""), "zero distance"))
            continue
        checked += 1
        if abs(value / distance - factor) > 0.01:
            disagreeing.append((record.first(5, ""), value, distance))
    assert checked == 560
    assert disagreeing == [], "a dimension whose value is not its own distance is a unit conflict"
