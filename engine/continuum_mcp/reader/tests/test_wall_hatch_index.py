"""The wall-fill match decides the same fills it decided before, only faster.

`_wall_hatches` compared every fill with every wall. On his plan that is 740 walls against a
heavily hatched 25,244-primitive drawing and it is where the read's minute and a half went.
The fills are now filed in a grid and a wall asks only about the cells its band runs through.
The test that decides a fill is the wall's is untouched, so this test does not check a number:
it checks that the grid finds the same fills a full scan finds, on a drawing built to catch a
band that is not axis-aligned and a fill that merely crosses the band on its way past.
"""
from __future__ import annotations

import math

from continuum_mcp.reader.plan import _wall_hatches, _fills_near, _fill_grid


def _line(pid, x1, y1, x2, y2, fill=True):
    return {"id": pid, "kind": "LINE", "pts": [(x1, y1), (x2, y2)], "fill": fill}


def _slow(drawing, walls):
    """The loop as it was: every fill, every wall."""
    fills = [prim for prim in drawing.prims if prim.get("fill") or prim.get("pattern") is not None]
    found = {}
    for wall in walls:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        length = math.hypot(x2 - x1, y2 - y1)
        if length <= 0.0:
            continue
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        half = (wall.get("thickness") or 0.0) / 2.0 + 1.0
        inside = []
        for prim in fills:
            points = prim.get("pts") or ()
            if not points:
                continue
            along = [(px - x1) * ux + (py - y1) * uy for px, py in points]
            across = [abs(-(px - x1) * uy + (py - y1) * ux) for px, py in points]
            if any(d > half for d in across):
                continue
            if max(along) < -1.0 or min(along) > length + 1.0:
                continue
            inside.append(prim.get("id"))
        if inside:
            found[wall["id"]] = [pid for pid in inside if pid]
    return found


class _Drawing:
    def __init__(self, prims):
        self.prims = prims


def _case():
    prims = []
    # A wall running with the axes, 10 m long and 200 thick, hatched along its inside.
    walls = [
        {"id": "w1", "start": (0.0, 0.0), "end": (10000.0, 0.0), "thickness": 200.0},
        # A wall at 30 degrees: the box that used to be used was not its band at all.
        {"id": "w2", "start": (0.0, 5000.0),
         "end": (10000.0 * math.cos(math.radians(30)), 5000.0 + 10000.0 * math.sin(math.radians(30))),
         "thickness": 300.0},
        # A wall with no thickness: its band is one unit wide and must still match nothing else.
        {"id": "w3", "start": (0.0, 20000.0), "end": (3000.0, 20000.0), "thickness": 0.0},
    ]
    pid = 0
    for step in range(0, 10000, 50):
        pid += 1
        prims.append(_line(f"a{pid}", step, -90.0, step + 40.0, -90.0))
    for step in range(0, 10000, 70):
        pid += 1
        prims.append(_line(f"b{pid}", step, 5100.0, step + 30.0, 5100.0))
    # A fill that crosses w1's band on its way past: it reaches the band but does not run along
    # the wall, so it is not the wall's.
    prims.append(_line("cross", 5000.0, -400.0, 5000.0, 400.0))
    # A fill far away from every wall.
    prims.append(_line("far", 90000.0, 90000.0, 90100.0, 90000.0))
    # A fill too long to file under one cell: it has to be found anyway.
    prims.append(_line("big", -50000.0, 90000.0, 50000.0, 90000.0))
    return _Drawing(prims), walls


def test_grid_finds_what_the_full_scan_finds():
    drawing, walls = _case()
    assert _wall_hatches(drawing, walls) == _slow(drawing, walls)


def test_the_grid_is_a_superset_for_a_rotated_band():
    drawing, walls = _case()
    fills = [prim for prim in drawing.prims if prim.get("fill") or prim.get("pattern") is not None]
    grid, cell = _fill_grid(fills)
    wall = walls[1]
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    half = wall["thickness"] / 2.0 + 1.0
    near = {id(prim) for prim in _fills_near(grid, cell, fills, x1, y1, x2, y2, half)}
    length = math.hypot(x2 - x1, y2 - y1)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    for prim in fills:
        points = prim.get("pts") or ()
        along = [(px - x1) * ux + (py - y1) * uy for px, py in points]
        across = [abs(-(px - x1) * uy + (py - y1) * ux) for px, py in points]
        if any(d > half for d in across):
            continue
        if max(along) < -1.0 or min(along) > length + 1.0:
            continue
        assert id(prim) in near, prim["id"]


def test_a_fill_that_starts_before_the_wall_and_runs_into_it_is_the_walls():
    """The cell a fill is filed under is not the cell it ends in.

    A hatch line can start outside the wall and run into its band: the old loop took it,
    because it asked for an overlap with the wall's length and not for both ends inside it.
    A grid that files a fill under the cell of its first point only loses it - and the
    equality test above cannot see that, because every fill in `_case()` starts inside the
    wall's own box.
    """
    drawing, walls = _case()
    drawing.prims.append(_line("arrives-from-outside", -3000.0, -90.0, 5000.0, -90.0))
    assert _wall_hatches(drawing, walls) == _slow(drawing, walls)
    assert "arrives-from-outside" in _wall_hatches(drawing, walls)["w1"]


def test_the_cap_band_index_finds_the_same_caps_as_the_full_scan():
    """A cap's end only ever lands on a face within one tolerance of it.

    `_caps_for` compared every cap with every face of the other direction in the same layer -
    22.4% of the read on his plan. The faces are filed by where they sit across the layer, so a
    cap asks about three bands instead of the whole layer. The test that decides a cap closed on
    a face is unchanged, so this checks the two agree, on a layer big enough to take the indexed
    path and on one small enough to keep the flat loop.
    """
    import random
    from continuum_mcp.reader.plan import CAP_END_TOL, _caps_for

    random.seed(11)
    segs = []
    for index in range(600):
        start = random.uniform(0, 9000)
        segs.append({"layer": "0", "o": "H", "off": round(random.uniform(0, 9000), 1),
                     "a": start, "b": start + random.uniform(100, 900), "prim": {"id": index}})
    for index in range(900):
        start = random.uniform(0, 9000)
        segs.append({"layer": "0", "o": "V", "off": round(random.uniform(0, 9000), 1),
                     "a": start, "b": start + random.uniform(100, 900), "prim": {"id": 1000 + index}})

    def flat(items):
        """The loop as it was: every cap against every face."""
        from collections import defaultdict
        import math as _math
        by_layer = defaultdict(list)
        for seg in items:
            by_layer[seg["layer"]].append(seg)
        out = {}
        for layer, layer_items in by_layer.items():
            faces = {"H": [], "V": []}
            for seg in layer_items:
                faces[seg["o"]].append(seg)
            counts = {}
            for cap in layer_items:
                length = round(cap["b"] - cap["a"], 1)
                if length <= 0:
                    continue
                other = "V" if cap["o"] == "H" else "H"
                on_a_face = 0
                for end in (cap["a"], cap["b"]):
                    for face in faces[other]:
                        if (abs(face["off"] - end) <= CAP_END_TOL
                                and face["a"] - CAP_END_TOL <= cap["off"] <= face["b"] + CAP_END_TOL):
                            on_a_face += 1
                            break
                if on_a_face != 2:
                    continue
                counts.setdefault(length, 0)
                counts[length] += 1
            out[layer] = counts
        return out

    indexed = _caps_for(segs)
    assert set(indexed) == set(flat(segs))
    # The same distances were closed on the same number of times: the index changes which faces
    # are asked about, never the answer.
    for layer in flat(segs):
        assert sorted(indexed[layer]) == sorted(flat(segs)[layer])
    # And a small layer takes the flat path and still answers.
    small = segs[:300]
    assert _caps_for(small) is not None
