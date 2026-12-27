"""A wall face is broken where the drawing crosses it, and it is still one face.

On a real plan the two faces of one wall are cut at different places - an opening on one side,
a partition on the other - so pairing the pieces asks a short piece to overlap another short
piece. On Overall_Plan.dwg that refused every pair whose thickness was a wall's thickness:
1,810,693 no_overlap on layer 'blocks' axis V out of 2,255,686 pairs, and kept 0. The layer
came back with no walls and the page said the drawing had none.
"""

from continuum_mcp.reader.plan import _bodies, _join_collinear


def _seg(layer, axis, offset, start, end, prim):
    return {"layer": layer, "o": axis, "off": offset, "a": start, "b": end, "prim": prim}


def test_the_pieces_of_one_face_become_the_face():
    segs = [_seg("blocks", "H", 0.0, 0.0, 4000.0, "p1"),
            _seg("blocks", "H", 200.0, 0.0, 1000.0, "p2"),
            _seg("blocks", "H", 200.0, 1000.0, 2500.0, "p3"),
            _seg("blocks", "H", 200.0, 2500.0, 4000.0, "p4")]
    joined = _join_collinear(segs)
    assert len(joined) == 2, joined
    face = [seg for seg in joined if seg["off"] == 200.0][0]
    assert (face["a"], face["b"]) == (0.0, 4000.0), face
    # Nothing is dropped: the face keeps the primitives it was drawn from.
    assert face["prims"] == ["p2", "p3", "p4"], face


def test_the_joined_faces_pair_into_the_wall_they_draw():
    segs = [_seg("blocks", "H", 0.0, 0.0, 4000.0, "p1"),
            _seg("blocks", "H", 200.0, 0.0, 1000.0, "p2"),
            _seg("blocks", "H", 200.0, 1000.0, 2500.0, "p3"),
            _seg("blocks", "H", 200.0, 2500.0, 4000.0, "p4")]
    # Unjoined, the long face overlaps each piece by less than a wall's length and the wall is
    # lost; joined, it is one 200 mm wall 4,000 mm long.
    bodies = _bodies(_join_collinear(segs))
    assert len(bodies) == 1, bodies
    body = bodies[0]
    assert body["t"] == 200.0, body
    assert (body["a"], body["b"]) == (0.0, 4000.0), body


def test_two_faces_with_a_real_gap_between_them_stay_two():
    """Joining bridges drawing precision, not a gap a person drew.

    A wall face is drawn in pieces that touch; a 50 mm gap between two lines is a break in the
    drawing, and a join that spans it would invent a wall across an opening.
    """
    segs = [_seg("blocks", "H", 0.0, 0.0, 1000.0, "p1"),
            _seg("blocks", "H", 0.0, 1050.0, 2000.0, "p2")]
    joined = _join_collinear(segs)
    assert len(joined) == 2, joined


def test_every_wall_the_page_draws_says_where_it_came_from():
    """The model's wall dict is a hand-written list of keys, and a key it leaves out is a fact
    the reader measured and the page never saw: `hatch_prims` went missing that way once.

    The parent's decision, 07:35: recognition comes from the geometry and a layer is a hint, so
    every wall carries the source that found it and a confidence beside it - on the model the
    page draws, not only on the plan the reader built.
    """
    from pathlib import Path

    from continuum_mcp.core_geometry import read_drawing

    sample = (Path(__file__).resolve().parents[2] / "ci" / "drawings" / "synthetic-plan-187.dxf")
    walls = read_drawing(str(sample))["model"]["walls"]
    assert len(walls) == 187, f"the walled drawing has 187 walls, this reading found {len(walls)}"
    for wall in walls:
        assert wall["wall_source"] in ("geometry", "layer", "axis"), wall.get("wall_source")
        confidence = wall.get("confidence") or {}
        assert isinstance(confidence.get("score"), float), wall
        assert "thickness_in_band" in confidence, wall
