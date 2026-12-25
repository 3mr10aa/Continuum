"""Two entities drawn on top of each other are two entities, and each needs its own name.

A DXF carries a handle per entity, and a file that carries none still needs a name per primitive.
The reader made one out of the geometry alone, so two identical entities got the same name - and a
pair of them, refused for having no separation, read as one face meeting itself. The position in
the file is what tells them apart.
"""
from pathlib import Path

from continuum_mcp.reader.drawing import open_drawing

# Two identical LINEs on one layer, no handles in the file: the only thing that distinguishes
# them is that one is written before the other.
FIXTURE = Path(__file__).parent / "fixtures" / "coincident_faces.dxf"


def test_two_identical_entities_are_not_given_one_name():
    drawing = open_drawing(str(FIXTURE))
    # The two lines drawn on y=0, one on top of the other; the file's other two lines are the
    # caps at their ends, which are not identical to anything.
    lines = [prim for prim in drawing.prims
             if prim["type"] == "line" and {q[1] for q in prim["pts"]} == {0}]
    assert len(lines) == 2, [(prim["type"], prim.get("handle")) for prim in drawing.prims]
    assert lines[0]["pts"] == lines[1]["pts"], "the fixture is meant to be two identical lines"
    names = [prim.get("handle") for prim in lines]
    assert all(names), names
    assert names[0] != names[1], names


def test_the_name_is_stable_for_a_file_read_twice():
    """A name that changes between two reads of one file is not a name anyone can compare by."""
    first = [prim.get("handle") for prim in open_drawing(str(FIXTURE)).prims]
    second = [prim.get("handle") for prim in open_drawing(str(FIXTURE)).prims]
    assert first == second, (first, second)
    assert len(set(first)) == len(first), first
