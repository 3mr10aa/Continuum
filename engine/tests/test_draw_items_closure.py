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


def test_draw_items_keep_space_and_element_separate_from_line_weight():
    prim = {"type": "line", "id": "p1", "layer": "wall", "pts": [(0, 0), (10, 0)]}
    drawing = SimpleNamespace(layers={"wall": {"lineweight": 70}},
                              prims=[dict(prim, space="paper"), dict(prim, space=""), prim])
    items = draw_items(drawing, {"walls": [{"id": "w1", "prims": ["p1"], "thickness": 200}]})
    assert [(item["sp"], item["space_source"]) for item in items] == [
        ("paper", "read"), ("", "read"), ("model", "default")
    ]
    assert all(item["eid"] == "w1" and item["w"] == 0.7 and "thickness" not in item for item in items)
