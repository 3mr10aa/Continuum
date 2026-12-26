"""The wall reference holds two cases before it is used to judge anything.

Two numbers were withdrawn last night - 66 walls unmatched, then 201 - because the reference they
came from was wrong twice: once it held only LINE records (a wall's face is often an LWPOLYLINE),
and once the polyline vertices were read in the wrong order. A reference that has not been shown to
give the right answer on a known case is not a reference, it is a third opinion.

So the reference is tested first, on the two cases that pin it from both ends:

- W001's faces lie on a drawn polyline (C0394), so the distance must be 0.0 - if it is not, the
  reference is wrong, not the wall.
- F009's faces stand 33.5 m from any line on the drawing, so the distance must be large - a
  reference that returns zero for everything returns zero for the wrong things too.
"""

import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")

WALL_LAYERS = {"a_bu_drywall_s", "a_bu_concrete_s", "a_bu_masonry_s"}


def _records(path):
    """Every DXF record with all of its 10/20 pairs, in the order they appear."""
    with open(path, "r", errors="ignore") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    record, points = None, []
    for index in range(0, len(lines) - 1, 2):
        code, value = lines[index].strip(), lines[index + 1].strip()
        if code == "0":
            if record is not None:
                record["_points"] = points
                yield record
            record, points = {"0": value}, []
        elif code in ("10", "20"):
            points.append((code, float(value)))
        elif record is not None:
            record.setdefault(code, value)
    if record is not None:
        record["_points"] = points
        yield record


def _segments(path):
    """Every straight piece of the wall layers' linework, in millimetres."""
    segments = []
    for record in _records(path):
        layer = (record.get("8", "") or "").lower()
        if layer not in WALL_LAYERS:
            continue
        kind = record.get("0")
        if kind == "LINE":
            segments.append(((float(record.get("10", 0)) * 1000.0,
                              float(record.get("20", 0)) * 1000.0),
                             (float(record.get("11", 0)) * 1000.0,
                              float(record.get("21", 0)) * 1000.0)))
        elif kind == "LWPOLYLINE":
            xs = [value for code, value in record["_points"] if code == "10"]
            ys = [value for code, value in record["_points"] if code == "20"]
            vertices = [(x * 1000.0, y * 1000.0) for x, y in zip(xs, ys)]
            segments.extend(zip(vertices, vertices[1:]))
            if record.get("70", "0").strip() == "1" and len(vertices) > 2:
                segments.append((vertices[-1], vertices[0]))
        elif kind == "ARC":
            centre = (float(record.get("10", 0)) * 1000.0, float(record.get("20", 0)) * 1000.0)
            radius = float(record.get("40", 0)) * 1000.0
            start = math.radians(float(record.get("50", 0)))
            end = math.radians(float(record.get("51", 0)))
            if end <= start:
                end += 2.0 * math.pi
            steps = 16
            points = [(centre[0] + radius * math.cos(start + (end - start) * k / steps),
                       centre[1] + radius * math.sin(start + (end - start) * k / steps))
                      for k in range(steps + 1)]
            segments.extend(zip(points, points[1:]))
    return segments


def _point_to_segment(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((point[0] - a[0]) * dx
                                                  + (point[1] - a[1]) * dy) / length))
    return math.hypot(point[0] - (a[0] + dx * t), point[1] - (a[1] + dy * t))


def _faces_of(wall):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    half = (wall.get("thickness") or 0.0) / 2.0
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    nx, ny = -(y2 - y1) / length, (x2 - x1) / length
    return [((x1 + nx * half * sign, y1 + ny * half * sign),
             (x2 + nx * half * sign, y2 + ny * half * sign)) for sign in (1, -1)]


def _distance(wall, segments):
    """The worst point on either face, to the nearest drawn line - sampled along each face."""
    worst = 0.0
    for a, b in _faces_of(wall):
        for k in range(11):
            point = (a[0] + (b[0] - a[0]) * k / 10.0, a[1] + (b[1] - a[1]) * k / 10.0)
            worst = max(worst, min(_point_to_segment(point, s0, s1) for s0, s1 in segments))
    return worst


@pytest.fixture
def drawing_and_segments(drawing_path):
    from continuum_mcp.reader.model import build_model

    return build_model(str(drawing_path)), _segments(str(drawing_path))


def test_the_reference_is_every_straight_piece_of_the_three_wall_layers(drawing_and_segments):
    _, segments = drawing_and_segments
    assert len(segments) > 1000, "the wall layers carry lines, polylines and arcs; all of them count"


def test_w001_sits_on_the_drawn_line(drawing_and_segments):
    """Its face is a drawn polyline (C0394), so the reference must find it at zero."""
    model, segments = drawing_and_segments
    wall = next(w for w in model["walls"] if w["id"] == "W001")
    assert _distance(wall, segments) == pytest.approx(0.0, abs=0.5)


def test_f009_is_off_the_drawn_line_by_a_named_amount(drawing_and_segments):
    """A reference that answers zero for this one is answering zero for everything.

    With the complete reference F009 is 140 mm off, not the 33.5 m the incomplete one reported: the
    line it belongs to is a polyline, and a reference that held only LINE records could not see it.
    140 mm is a real mismatch and a small one - the number to look at is 140, not 33,500.
    """
    model, segments = drawing_and_segments
    wall = next(w for w in model["walls"] if w["id"] == "F009")
    distance = _distance(wall, segments)
    assert distance == pytest.approx(140.0, abs=1.0)
    assert distance > 0.5, "a reference that returns zero for this one returns zero for everything"
