from types import SimpleNamespace

from continuum_mcp.core_geometry import draw_items


def test_polyline_closure_is_carried_without_a_duplicate_vertex():
    # DXF stores closure separately from vertices, so dropping the flag drops an edge.
    corners = [(0, 0), (10, 0), (10, 10), (0, 10)]
    prim = {"type": "poly", "pts": corners, "space": "model"}
    drawing = SimpleNamespace(layers={}, prims=[dict(prim, closed=True),
                                                dict(prim, closed=False), prim])
    closed, opened, unknown = draw_items(drawing)
    assert closed["closed"] is True
    assert opened["closed"] is False
    assert "closed" not in unknown
    assert closed["p"] == [[x, y] for x, y in corners]
