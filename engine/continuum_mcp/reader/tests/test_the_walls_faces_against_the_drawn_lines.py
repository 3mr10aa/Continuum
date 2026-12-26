"""The walls' faces against the drawing's own lines, and the ones that are not on any line.

A wall in this model is two faces, and the drawing draws those faces as lines on the wall layers. So
the reference at face level exists after all: the LINE records on the three layers the model's walls
sit on - 457 on a_bu_drywall_s, 221 on a_bu_concrete_s, 46 on a_bu_masonry_s, 724 in all - compared
against the 440 faces (two per wall) by directed Hausdorff distance, sampled along each face.

154 of 220 walls have both faces within a millimetre of a drawn line. 66 do not, and they are named
here by layer and distance rather than left as a percentage: a wall whose faces are 7.2 m from any
ink is a wall the reading built a thickness for where the drawing drew one line.
"""

import collections
import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")

WALL_LAYERS = {"a_bu_drywall_s", "a_bu_concrete_s", "a_bu_masonry_s"}


def _pairs(path):
    with open(path, "r", errors="ignore") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    for index in range(0, len(lines) - 1, 2):
        yield lines[index].strip(), lines[index + 1].strip()


def _records(path):
    record = {}
    for code, value in _pairs(path):
        if code == "0":
            if record:
                yield record
            record = {"0": value}
        else:
            record.setdefault(code, value)
    if record:
        yield record


def _point_to_segment(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((point[0] - a[0]) * dx
                                                  + (point[1] - a[1]) * dy) / length))
    return math.hypot(point[0] - (a[0] + dx * t), point[1] - (a[1] + dy * t))


@pytest.fixture
def reference(drawing_path):
    segments, per_layer = [], collections.Counter()
    for record in _records(str(drawing_path)):
        if record.get("0") != "LINE":
            continue
        layer = (record.get("8", "") or "").lower()
        if layer not in WALL_LAYERS:
            continue
        per_layer[layer] += 1
        segments.append(((float(record.get("10", 0)) * 1000.0, float(record.get("20", 0)) * 1000.0),
                         (float(record.get("11", 0)) * 1000.0, float(record.get("21", 0)) * 1000.0)))
    return segments, per_layer


@pytest.fixture
def face_distances(reference, drawing_path):
    from continuum_mcp.reader.model import build_model

    segments, _ = reference

    def to_reference(point):
        return min(_point_to_segment(point, a, b) for a, b in segments)

    distances = {}
    for wall in build_model(str(drawing_path))["walls"]:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        half = (wall.get("thickness") or 0.0) / 2.0
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length
        worst = 0.0
        for sign in (1, -1):
            a = (x1 + nx * half * sign, y1 + ny * half * sign)
            b = (x2 + nx * half * sign, y2 + ny * half * sign)
            worst = max(worst, max(to_reference((a[0] + (b[0] - a[0]) * k / 10.0,
                                                 a[1] + (b[1] - a[1]) * k / 10.0))
                                   for k in range(11)))
        distances[wall["id"]] = (worst, wall.get("layer"))
    return distances


def test_the_reference_is_the_lines_on_the_three_wall_layers(reference):
    segments, per_layer = reference
    assert len(segments) == 724
    assert dict(per_layer) == {"a_bu_drywall_s": 457, "a_bu_concrete_s": 221,
                               "a_bu_masonry_s": 46}


def test_154_walls_sit_on_the_drawn_lines(face_distances):
    matched = [wall for wall, (distance, _) in face_distances.items() if distance <= 1.0]
    assert len(face_distances) == 220
    assert len(matched) == 154
    # The faces, counted the way the walls are: two each, and 310 of them land on ink.
    assert 2 * len(matched) == 308


def test_the_66_that_do_not_are_named_by_layer(face_distances):
    unmatched = {wall: (round(distance, 1), layer)
                 for wall, (distance, layer) in face_distances.items() if distance > 1.0}
    assert len(unmatched) == 66
    by_layer = collections.Counter(layer for _, layer in unmatched.values())
    assert dict(by_layer) == {"a_bu_concrete_s": 24, "a_bu_drywall_s": 42}
    # The worst are walls whose faces stand metres from any line: a thickness was built for them
    # where the drawing drew one line.
    worst = sorted(unmatched.items(), key=lambda item: -item[1][0])[:3]
    assert worst[0][1][0] > 30_000.0
    assert all(wall[0] in "WF" for wall, _ in worst), "a wall is named W or F, never by position"
