"""The plates' faces against the concrete layer's own lines.

A plate in this model is a segment with a thickness, on a_bu_concrete_s, and the drawing draws the
faces of those segments as lines on the same layer. The reference is those 221 LINE records, read
from the file's records with nothing from the reader.

16 of the 20 plates have both faces within a millimetre of a drawn line. 4 - P012, P013, P014, P015 -
sit 360 mm off, all four by the same amount, which is a thickness read differently rather than a
plate in the wrong place. They are named and not adjusted: four plates out by one number is a
question about that number, not four separate mistakes.
"""

import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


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
def plate_distances(drawing_path):
    from continuum_mcp.reader.model import build_model

    reference = [((float(r.get("10", 0)) * 1000.0, float(r.get("20", 0)) * 1000.0),
                  (float(r.get("11", 0)) * 1000.0, float(r.get("21", 0)) * 1000.0))
                 for r in _records(str(drawing_path))
                 if r.get("0") == "LINE" and (r.get("8", "") or "").lower() == "a_bu_concrete_s"]
    assert len(reference) == 221

    def to_reference(point):
        return min(_point_to_segment(point, a, b) for a, b in reference)

    distances = {}
    for plate in build_model(str(drawing_path))["plates"]:
        (x1, y1), (x2, y2) = plate["start"], plate["end"]
        half = (plate.get("thickness") or 0.0) / 2.0
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length
        worst = 0.0
        for sign in (1, -1):
            a = (x1 + nx * half * sign, y1 + ny * half * sign)
            b = (x2 + nx * half * sign, y2 + ny * half * sign)
            worst = max(worst, max(to_reference((a[0] + (b[0] - a[0]) * k / 10.0,
                                                 a[1] + (b[1] - a[1]) * k / 10.0))
                                   for k in range(11)))
        distances[plate["id"]] = round(worst, 1)
    return distances


def test_sixteen_plates_sit_on_the_concrete_lines(plate_distances):
    assert len(plate_distances) == 20
    matched = [plate for plate, distance in plate_distances.items() if distance <= 1.0]
    assert len(matched) == 16


def test_the_four_that_are_off_are_off_by_the_same_number(plate_distances):
    unmatched = {plate: distance for plate, distance in plate_distances.items() if distance > 1.0}
    assert sorted(unmatched) == ["P012", "P013", "P014", "P015"]
    assert set(unmatched.values()) == {360.0}, (
        "four plates out by one number is a question about that number, not four mistakes")
