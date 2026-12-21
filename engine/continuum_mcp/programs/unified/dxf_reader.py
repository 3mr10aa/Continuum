# SPDX-License-Identifier: GPL-3.0-or-later
"""ASCII DXF reader with no third-party packages.

Handles LINE, LWPOLYLINE/POLYLINE (with bulges), CIRCLE, ARC, ELLIPSE, SPLINE
(approximated), TEXT, MTEXT, ATTRIB, DIMENSION, LEADER, HATCH, SOLID and INSERT
(nested blocks, scale, rotation, arrays, mirrored extrusion). Anything else is
COUNTED in `unsupported`, never silently dropped. DWG is handed to LibreDWG's `dwg2dxf` when it is on PATH.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INSUNITS_TO_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}
MAX_BYTES = 200 * 1024 * 1024
MAX_ENTITIES = 300_000
MAX_DEPTH = 8
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)  # x' = a*x + c*y + e ; y' = b*x + d*y + f


#: The reader boundary's exit codes (contract 1.10): a failure is a number, not an exception
#: inside the application. 0 read, 2 refused or unreadable, 3 read but partial, 4 not installed,
#: 5 the reader failed, 6 it timed out.
EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6


class DxfError(ValueError):
    """A read that did not happen. `exit_code` carries the boundary's number."""

    exit_code = EXIT_REFUSED


def _compose(m, n):
    """Transform that applies n first, then m."""
    a, b, c, d, e, f = m
    g, h, i, j, k, ell = n
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j,
            a * k + c * ell + e, b * k + d * ell + f)


def _apply(m, p):
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


def _clean_text(s: str) -> str:
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace("%%c", "Ø").replace("%%C", "Ø").replace("%%d", "°").replace("%%p", "±")
    s = s.replace("\\P", " ").replace("\\~", " ")
    s = re.sub(r"\\[ACFHQTWfp][^;\\{}]*;", "", s)
    s = re.sub(r"\\[LlOoKk]", "", s)
    return s.replace("{", "").replace("}", "").strip()


class _Record:
    __slots__ = ("kind", "data", "children")

    def __init__(self, kind):
        self.kind, self.data, self.children = kind, [], []

    def first(self, code, default=None):
        for c, v in self.data:
            if c == code:
                return v
        return default

    def num(self, code, default=0.0):
        value = self.first(code)
        if value is None:
            return default
        try:
            number = float(value)
        except ValueError as exc:
            raise DxfError(f"{self.kind}: group {code} is not a number: {value!r}") from exc
        if not math.isfinite(number):
            raise DxfError(f"{self.kind}: group {code} is not finite")
        return number


def _records(text: str):
    lines = text.splitlines()
    current = None
    for i in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[i].strip())
        except ValueError as exc:
            raise DxfError(f"line {i + 1}: expected a group code, got {lines[i][:30]!r}") from exc
        value = lines[i + 1].rstrip("\r")
        if code == 0:
            if current is not None:
                yield current
            current = _Record(value.strip())
        elif current is not None:
            current.data.append((code, value))
    if current is not None:
        yield current


def _group(records):
    """Attach VERTEX/ATTRIB children to their POLYLINE/INSERT."""
    out, parent = [], None
    for r in records:
        if parent is not None:
            if r.kind in ("VERTEX", "ATTRIB"):
                parent.children.append(r)
                continue
            if r.kind == "SEQEND":
                parent = None
                continue
            parent = None
        out.append(r)
        if r.kind == "POLYLINE" or (r.kind == "INSERT" and r.first(66, "0").strip() == "1"):
            parent = r
    return out


def _arc_points(cx, cy, radius, start, sweep):
    steps = max(2, int(abs(sweep) / (math.pi / 16)) + 1)
    return [(cx + radius * math.cos(start + sweep * i / steps),
             cy + radius * math.sin(start + sweep * i / steps)) for i in range(steps + 1)]


def _bulge_points(p, q, bulge):
    """Intermediate points of a polyline arc segment (excluding both ends)."""
    chord = math.dist(p, q)
    if abs(bulge) < 1e-9 or chord < 1e-9:
        return []
    sweep = 4 * math.atan(bulge)
    radius = chord / (2 * math.sin(abs(sweep) / 2))
    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    nx, ny = -(q[1] - p[1]) / chord, (q[0] - p[0]) / chord
    offset = radius * math.cos(abs(sweep) / 2) * (1 if bulge > 0 else -1)
    cx, cy = mx + nx * offset, my + ny * offset
    start = math.atan2(p[1] - cy, p[0] - cx)
    return _arc_points(cx, cy, radius, start, sweep)[1:-1]


def _with_bulges(vertices, closed):
    points = []
    for i, (p, bulge) in enumerate(vertices):
        points.append(p)
        if i + 1 < len(vertices) or closed:
            points += _bulge_points(p, vertices[(i + 1) % len(vertices)][0], bulge)
    return points


# The kinds that describe the drawing rather than the building: read whole, kept as
# annotations, never counted as geometry.
ANNOTATION_TYPES = ("dimension", "hatch", "leader")


def _primitive(r: _Record):
    """One record -> dict in world coordinates of its own space, or None."""
    base = {"layer": r.first(8, "0").strip(), "handle": r.first(5, "").strip(), "closed": False}
    mirrored = r.num(230, 1.0) < 0

    def mx(p):
        return (-p[0], p[1]) if mirrored else p

    k = r.kind
    if k == "LINE":
        return {**base, "type": "line", "pts": [(r.num(10), r.num(20)), (r.num(11), r.num(21))]}
    if k in ("LWPOLYLINE", "POLYLINE"):
        flags = int(r.num(70))
        if k == "POLYLINE" and flags & (16 | 64):
            return None
        vertices = []
        if k == "LWPOLYLINE":
            x = None
            for code, value in r.data:
                if code == 10:
                    x = float(value)
                elif code == 20 and x is not None:
                    vertices.append([(x, float(value)), 0.0])
                    x = None
                elif code == 42 and vertices:
                    vertices[-1][1] = float(value)
        else:
            vertices = [[(v.num(10), v.num(20)), v.num(42)] for v in r.children if v.kind == "VERTEX"]
        closed = bool(flags & 1)
        points = [mx(p) for p in _with_bulges(vertices, closed)]
        return {**base, "type": "poly", "pts": points, "closed": closed} if len(points) > 1 else None
    if k in ("CIRCLE", "ARC"):
        cx, cy, radius = r.num(10), r.num(20), r.num(40)
        if radius <= 0:
            return None
        if k == "CIRCLE":
            points = _arc_points(cx, cy, radius, 0, 2 * math.pi)[:-1]
            return {**base, "type": "circle", "pts": [mx(p) for p in points], "closed": True,
                    "center": mx((cx, cy)), "r": radius}
        start, end = math.radians(r.num(50)), math.radians(r.num(51))
        sweep = (end - start) % (2 * math.pi)
        return {**base, "type": "poly", "pts": [mx(p) for p in _arc_points(cx, cy, radius, start, sweep)]}
    if k == "ELLIPSE":
        cx, cy, ax, ay, ratio = r.num(10), r.num(20), r.num(11), r.num(21), r.num(40, 1.0)
        a, b = r.num(41, 0.0), r.num(42, 2 * math.pi)
        sweep = (b - a) % (2 * math.pi) or 2 * math.pi
        side = -1 if mirrored else 1
        points = []
        for i in range(33):
            t = a + sweep * i / 32
            points.append((cx + ax * math.cos(t) - side * ay * ratio * math.sin(t),
                           cy + ay * math.cos(t) + side * ax * ratio * math.sin(t)))
        return {**base, "type": "poly", "pts": points, "closed": sweep >= 2 * math.pi - 1e-6, "approx": True}
    if k == "SPLINE":
        def pairs(cx_, cy_):
            found, x = [], None
            for code, value in r.data:
                if code == cx_:
                    x = float(value)
                elif code == cy_ and x is not None:
                    found.append((x, float(value)))
                    x = None
            return found
        points = pairs(11, 21) or pairs(10, 20)
        if len(points) < 2:
            return None
        return {**base, "type": "poly", "pts": points, "closed": bool(int(r.num(70)) & 1), "approx": True}
    # ATTDEF is the definition an INSERT's ATTRIB fills in: the same text codes as TEXT (1 is
    # its default value, 10/20 its position), and it was the last record type still counted as
    # unread in Amr's plan - sixteen of them. Read as text, it draws where the block puts it.
    if k in ("TEXT", "ATTRIB", "MTEXT", "ATTDEF"):
        raw = "".join(v for c, v in r.data if c in (3, 1)) if k == "MTEXT" else r.first(1, "")
        point = (r.num(10), r.num(20))
        if k != "MTEXT" and r.first(11) is not None and (int(r.num(72)) or int(r.num(73) or r.num(74))):
            point = (r.num(11), r.num(21))
        text = _clean_text(raw)
        if not text:
            return None
        return {**base, "type": "text", "pts": [point if k == "MTEXT" else mx(point)], "text": text}
    if k == "DIMENSION":
        return _dimension_primitive(r, base, mx)
    if k == "LEADER":
        return _leader_primitive(r, base, mx)
    if k == "SOLID":
        # A SOLID stores its four corners in the order p1, p2, p3, p4 and draws them p1-p2-p4-p3;
        # a three-corner solid repeats the last point.
        corners = [(r.num(10), r.num(20)), (r.num(11), r.num(21)),
                   (r.num(12), r.num(22)), (r.num(13), r.num(23))]
        if corners[2] == corners[3]:
            points = [corners[0], corners[1], corners[2]]
        else:
            points = [corners[0], corners[1], corners[3], corners[2]]
        return {**base, "type": "solid", "pts": [mx(p) for p in points], "closed": True}
    if k == "POINT":
        # A point is a marker: the file states where it sits and nothing else. Its position is
        # the whole of it, so it travels as one point. The marker's size is the page's, not the
        # file's, and nothing here invents one.
        return {**base, "type": "point", "pts": [mx((r.num(10), r.num(20)))]}
    if k == "HATCH":
        paths = _hatch_paths(r, mx)
        if not paths:
            return None
        return {**base, "type": "hatch", "pts": paths[0], "closed": True,
                "pattern": (r.first(2, "") or "").strip(), "solid": bool(int(r.num(70))),
                "paths": len(paths), "area": _area(paths[0])}
    return None


def _area(points) -> float:
    """The area a closed boundary encloses: the shoelace sum, always positive.

    A hatch is a filled region, and the number that says how much it fills is the area of its
    boundary - the same number the ezdxf reader reports, so a page cannot tell which reader
    answered.
    """
    total = 0.0
    n = len(points)
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        total += x0 * y1 - x1 * y0
    return abs(total) / 2.0


def _dimension_primitive(r, base, mx):
    """DIMENSION: its own definition points, its measurement and its style text.

    The graphics of a dimension live in an anonymous block (*D...) that is never inserted, so the
    entity's own group codes are what a reader can honestly take: where the dimension is drawn, the
    extension line origins, the text position, and the measurement the file itself states.
    """
    points = []
    for xc, yc in ((10, 20), (13, 23), (14, 24), (11, 21)):
        if r.first(xc) is not None and r.first(yc) is not None:
            points.append(mx((r.num(xc), r.num(yc))))
    if not points:
        return None
    measurement = r.first(42)
    try:
        measurement = float(measurement) if measurement is not None else None
    except ValueError:
        measurement = None
    if measurement is None:
        # A file that was never rendered states no measurement (code 42), so the number the
        # dimension stands for is the distance between its own definition points - which is
        # what the dimension draws. Without this the page had a dimension and no number.
        p13 = (r.num(13), r.num(23)) if r.first(13) is not None and r.first(23) is not None else None
        p14 = (r.num(14), r.num(24)) if r.first(14) is not None and r.first(24) is not None else None
        if p13 and p14:
            measurement = math.hypot(p14[0] - p13[0], p14[1] - p13[1])
    return {**base, "type": "dimension", "pts": points,
            "measurement": measurement,
            "text": _clean_text(r.first(1, "") or ""),
            "dimtype": int(r.num(70)),
            "style": (r.first(3, "") or "").strip(),
            "block": (r.first(2, "") or "").strip()}


def _leader_primitive(r, base, mx):
    """LEADER: the vertex chain the arrow follows (code 76 states how many)."""
    count = int(r.num(76)) if r.first(76) is not None else None
    points, x = [], None
    for code, value in r.data:
        if code == 10:
            x = float(value)
        elif code == 20 and x is not None:
            points.append(mx((x, float(value))))
            x = None
    if count is not None:
        points = points[:count]
    if len(points) < 2:
        return None
    return {**base, "type": "leader", "pts": points, "style": (r.first(3, "") or "").strip()}


def _hatch_paths(r, mx):
    """HATCH: one boundary path per entry, from the polyline or edge form the file states.

    Group codes are read in order because a HATCH is a sequence, not a bag: 91 states how many
    paths follow, 92 the path type, and inside a path 93 how many vertices or edges to expect.
    """
    data = list(r.data)
    start = next((i for i, (c, _v) in enumerate(data) if c == 91), None)
    if start is None:
        return []
    try:
        count_paths = int(float(data[start][1]))
    except ValueError:
        return []
    i, paths = start + 1, []
    for _ in range(count_paths):
        while i < len(data) and data[i][0] != 92:
            i += 1
        if i >= len(data):
            break
        try:
            flag = int(float(data[i][1]))
        except ValueError:
            break
        i += 1
        points = []
        if flag & 2:
            vertices = 0
            while i < len(data) and data[i][0] in (72, 73, 93):
                if data[i][0] == 93:
                    try:
                        vertices = int(float(data[i][1]))
                    except ValueError:
                        vertices = 0
                i += 1
            got, x = 0, None
            while i < len(data) and got < vertices:
                code, value = data[i]
                if code == 10:
                    x = float(value)
                elif code == 20 and x is not None:
                    points.append(mx((x, float(value))))
                    x = None
                    got += 1
                elif code in (97, 75, 76, 98, 450, 470):
                    break
                i += 1
        else:
            while i < len(data) and data[i][0] != 93:
                i += 1
            if i >= len(data):
                break
            try:
                edges = int(float(data[i][1]))
            except ValueError:
                break
            i += 1
            for _edge in range(edges):
                while i < len(data) and data[i][0] != 72:
                    i += 1
                if i >= len(data):
                    break
                try:
                    kind = int(float(data[i][1]))
                except ValueError:
                    break
                i += 1
                segment = {"start": None, "end": None, "centre": None, "radius": None,
                           "start_angle": None, "end_angle": None}
                while i < len(data) and data[i][0] not in (72, 92, 97, 75, 76, 98, 450, 470):
                    code, value = data[i]
                    if code == 10:
                        segment["start"] = float(value)
                    elif code == 20 and segment["start"] is not None:
                        segment["start"] = (segment["start"], float(value))
                    elif code == 11:
                        segment["centre"] = float(value)
                    elif code == 21 and segment["centre"] is not None:
                        segment["centre"] = (segment["centre"], float(value))
                    elif code == 40:
                        segment["radius"] = float(value)
                    elif code == 50:
                        segment["start_angle"] = float(value)
                    elif code == 51:
                        segment["end_angle"] = float(value)
                    i += 1
                if kind == 1 and segment["start"] and segment["centre"]:
                    points += [mx(segment["start"]), mx(segment["centre"])]
                elif kind == 2 and segment["centre"] and segment["radius"]:
                    a0 = math.radians(segment["start_angle"] or 0.0)
                    a1 = math.radians(segment["end_angle"] or 360.0)
                    sweep = (a1 - a0) % (2 * math.pi) or 2 * math.pi
                    arc = _arc_points(segment["centre"][0], segment["centre"][1],
                                      segment["radius"], a0, sweep)
                    points += [mx(p) for p in arc]
                elif segment["start"] and segment["centre"]:
                    points += [mx(segment["start"]), mx(segment["centre"])]
                elif segment["start"]:
                    points.append(mx(segment["start"]))
        if len(points) >= 2:
            paths.append(points)
    return paths


class _Expander:
    def __init__(self, blocks):
        self.blocks = blocks
        self.out = []
        self.unsupported = {}
        # A dimension, a hatch and a leader are what the drawing says about the building, not
        # the building: their own lines are not geometry and a page that counted them as walls
        # counted a dimension's arrow as a wall. They are kept whole here, with the numbers the
        # file states, and never enter the entity list.
        self.annotations = []
        self._extents = {}

    def extent(self, name, depth=0):
        """Bounding box of a block's contents in block coordinates (base at origin)."""
        if name in self._extents:
            return self._extents[name]
        points = []
        base, records = self.blocks.get(name, ((0.0, 0.0), []))
        self._extents[name] = None  # guards against self-reference
        for r in records:
            if r.kind == "INSERT" and depth < MAX_DEPTH:
                child = r.first(2, "").strip()
                inner = self.extent(child, depth + 1)
                if inner:
                    m = self.matrix(r, self.blocks.get(child, ((0.0, 0.0), []))[0])
                    points += [_apply(m, (x, y)) for x in (inner[0], inner[2]) for y in (inner[1], inner[3])]
                continue
            e = _primitive(r)
            if e and e["type"] != "text":
                points += e["pts"]
        result = None
        if points:
            xs = [p[0] - base[0] for p in points]
            ys = [p[1] - base[1] for p in points]
            result = (min(xs), min(ys), max(xs), max(ys))
        self._extents[name] = result
        return result

    @staticmethod
    def matrix(r, base, column=0, row=0):
        px, py = r.num(10), r.num(20)
        sx, sy = r.num(41, 1.0), r.num(42, 1.0)
        angle = math.radians(r.num(50))
        cos, sin = math.cos(angle), math.sin(angle)
        dx, dy = column * r.num(44), row * r.num(45)
        place = (cos, sin, -sin, cos, px + cos * dx - sin * dy, py + sin * dx + cos * dy)
        local = (sx, 0.0, 0.0, sy, -base[0] * sx, -base[1] * sy)
        m = _compose(place, local)
        if r.num(230, 1.0) < 0:
            m = _compose((-1.0, 0.0, 0.0, 1.0, 0.0, 0.0), m)
        return m

    def emit(self, entity):
        if len(self.out) >= MAX_ENTITIES:
            raise DxfError(f"drawing expands to more than {MAX_ENTITIES} entities")
        self.out.append(entity)

    def walk(self, records, transform=IDENTITY, parent="", layer="", depth=0):
        for r in records:
            if r.first(67, "0").strip() == "1":
                continue  # paper space
            if r.kind == "INSERT":
                self.insert(r, transform, parent, layer, depth)
                continue
            e = _primitive(r)
            if e is None:
                self.unsupported[r.kind] = self.unsupported.get(r.kind, 0) + 1
                continue
            if parent:
                e["pts"] = [_apply(transform, p) for p in e["pts"]]
                if "center" in e:
                    e["center"] = _apply(transform, e["center"])
                    e["r"] *= math.hypot(transform[0], transform[1])
                if e["layer"] == "0":
                    e["layer"] = layer
                e["handle"] = f"{parent}/{e['handle'] or len(self.out)}"
                e["parent"] = parent
            elif not e["handle"]:
                e["handle"] = "g" + hashlib.sha1(repr((e["type"], e["pts"])).encode()).hexdigest()[:10]
            if e["type"] in ANNOTATION_TYPES:
                self.annotations.append(e)
                continue
            self.emit(e)

    def insert(self, r, transform, parent, layer, depth):
        name = r.first(2, "").strip()
        base, records = self.blocks.get(name, ((0.0, 0.0), []))
        own_layer = r.first(8, "0").strip()
        if own_layer == "0" and layer:
            own_layer = layer
        handle = r.first(5, "").strip() or f"i{len(self.out)}"
        if parent:
            handle = f"{parent}/{handle}"
        extent = self.extent(name) or (0.0, 0.0, 0.0, 0.0)
        columns, rows = max(1, int(r.num(70, 1))), max(1, int(r.num(71, 1)))
        if columns * rows > 10_000:
            raise DxfError("block array too large")
        for row in range(rows):
            for column in range(columns):
                m = _compose(transform, self.matrix(r, base, column, row))
                # matrix() maps block coordinates (not yet base-shifted) to the world.
                center = _apply(m, (base[0] + (extent[0] + extent[2]) / 2, base[1] + (extent[1] + extent[3]) / 2))
                scale_x, scale_y = math.hypot(m[0], m[1]), math.hypot(m[2], m[3])
                key = handle if rows * columns == 1 else f"{handle}[{row},{column}]"
                self.emit({"type": "insert", "name": name, "layer": own_layer, "handle": key,
                           "closed": False, "parent": parent,
                           "pts": [_apply(m, base)], "center": center,
                           "width": (extent[2] - extent[0]) * scale_x, "depth": (extent[3] - extent[1]) * scale_y,
                           "angle": math.atan2(m[1], m[0])})
                if depth < MAX_DEPTH:
                    self.walk(records, m, key, own_layer, depth + 1)
        for attribute in r.children:
            self.walk([attribute], transform, parent, layer, depth)


def records_of_text(text: str) -> dict:
    """Group-0 record counts by type, from DXF text: the file's own, or a converter's."""
    counts, section, named = {}, None, False
    structural = {"BLOCK", "ENDBLK", "SECTION", "ENDSEC", "EOF", "TABLE", "ENDTAB", "CLASS"}
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        code, value = lines[i].strip(), lines[i + 1].strip()
        if code == "0":
            named = False
            if value == "SECTION":
                section = "?"
            elif value == "ENDSEC":
                section = None
            elif section in ("ENTITIES", "BLOCKS") and value not in structural:
                counts[value] = counts.get(value, 0) + 1
        elif code == "2" and section == "?" and not named:
            section, named = value, True
    return counts


BINARY_SIG = b"AutoCAD Binary DXF\r\n\x1a\x00"

_STR_CODES = set(range(0, 10)) | set(range(100, 110)) | set(range(300, 310)) \
    | set(range(320, 370)) | set(range(390, 400)) | set(range(410, 420)) \
    | set(range(430, 440)) | set(range(470, 482)) | {999} | set(range(1000, 1010))
_DBL_CODES = set(range(10, 60)) | set(range(110, 150)) | set(range(210, 240)) \
    | set(range(460, 470)) | set(range(1010, 1060))
_INT16_CODES = set(range(60, 80)) | set(range(170, 180)) | set(range(270, 290)) \
    | set(range(370, 390)) | set(range(400, 410)) | {1060, 1070}
_INT32_CODES = set(range(90, 100)) | set(range(420, 430)) | set(range(440, 460)) | {1071}
_INT64_CODES = set(range(160, 170))
_BIN_CODES = set(range(310, 320))


def binary_to_text(raw: bytes) -> str:
    """A binary DXF as the same group code / value pairs an ASCII one carries.

    The envelope is a signature, then pairs: the code typed by its group (one byte, with
    255 escaping a two-byte code) and the value typed by that code. The files this project
    receives write the code as a two-byte little-endian number instead, so the width is
    taken from the first record (a code 0 in two bytes is 00 00 then "SECTION"). Decoding
    here keeps a binary drawing readable on a machine with no ezdxf installed.
    """
    if not raw.startswith(BINARY_SIG):
        raise ValueError("not a binary DXF")
    import struct
    i, n, out = len(BINARY_SIG), len(raw), []
    wide = raw[i + 1:i + 2] == b"\x00" and 32 <= raw[i + 2] < 127
    while i < n:
        if wide:
            if i + 2 > n:
                break
            code = raw[i] | (raw[i + 1] << 8); i += 2
        else:
            code = raw[i]; i += 1
            if code == 255:
                if i + 2 > n:
                    break
                code = int.from_bytes(raw[i:i + 2], "little"); i += 2
        if code in _STR_CODES:
            j = raw.find(b"\x00", i)
            if j < 0:
                break
            value = raw[i:j].decode("utf-8", errors="replace"); i = j + 1
        elif code in _DBL_CODES:
            if i + 8 > n:
                break
            value = repr(struct.unpack("<d", raw[i:i + 8])[0]); i += 8
        elif code in _INT16_CODES:
            if i + 2 > n:
                break
            value = str(struct.unpack("<h", raw[i:i + 2])[0]); i += 2
        elif code in _INT32_CODES:
            if i + 4 > n:
                break
            value = str(struct.unpack("<i", raw[i:i + 4])[0]); i += 4
        elif code in _INT64_CODES:
            if i + 8 > n:
                break
            value = str(struct.unpack("<q", raw[i:i + 8])[0]); i += 8
        elif 290 <= code <= 299:
            if i >= n:
                break
            value = str(raw[i]); i += 1
        elif code in _BIN_CODES:
            if i >= n:
                break
            ln = raw[i]; i += 1
            if i + ln > n:
                break
            value = raw[i:i + ln].hex(); i += ln
        else:
            # A code whose size this reader does not know: stop at the last whole pair
            # rather than slide the cursor by a guess and read noise as geometry.
            break
        out.append(f"{code}\n{value}\n")
    return "".join(out)


def _decode(raw: bytes) -> str:
    if raw.startswith(BINARY_SIG):
        return binary_to_text(raw)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1256", errors="replace")  # older Arabic drawings


def _converter_version(tool: str) -> str:
    """The converter's own version string, when it will tell us one."""
    for flag in ("--version", "-V"):
        try:
            done = subprocess.run([tool, flag], capture_output=True, timeout=20, text=True)
        except (subprocess.SubprocessError, OSError):
            continue
        text = (done.stdout or done.stderr or "").strip().splitlines()
        if done.returncode == 0 and text:
            return text[0][:120]
    return "version not reported"


def _dwg2dxf_path() -> str | None:
    """Where dwg2dxf is: the packaged LibreDWG first, then the person's own PATH.

    The packaged copy is the one the product downloaded and verified against a pinned
    hash (`local_runtime/libredwg.py`). PATH is honoured second, so a person who
    installed LibreDWG themselves keeps working exactly as before.
    """
    packaged = os.environ.get("CONTINUUM_LIBREDWG_DIR", "")
    if packaged:
        for name in ("dwg2dxf.exe", "dwg2dxf"):
            candidate = Path(packaged) / name
            if candidate.is_file():
                return str(candidate)
        for candidate in sorted(Path(packaged).rglob("dwg2dxf.exe")) + \
                sorted(Path(packaged).rglob("dwg2dxf")):
            if candidate.is_file():
                return str(candidate)
    return shutil.which("dwg2dxf")


def _dwg_to_dxf(path: Path) -> bytes:
    tool = _dwg2dxf_path()
    if not tool:
        raise ReaderMissing("DWG needs LibreDWG's dwg2dxf on PATH or in the packaged tools "
                            "directory (or save the drawing as ASCII DXF)")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.dxf"
        try:
            done = subprocess.run([tool, "-y", "-o", str(out), str(path)], capture_output=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise ReaderTimedOut(f"dwg2dxf did not finish in 300 s: {exc}") from exc
        if done.returncode != 0 or not out.exists():
            raise ReaderFailed(f"dwg2dxf exited {done.returncode} and wrote "
                               f"{'nothing' if not out.exists() else 'a file'}")
        return out.read_bytes()


class ReaderMissing(DxfError):
    exit_code = EXIT_MISSING


class ReaderFailed(DxfError):
    exit_code = EXIT_FAILED


class ReaderTimedOut(DxfError):
    exit_code = EXIT_TIMEOUT


class Unreadable(DxfError):
    exit_code = EXIT_REFUSED


def read_dxf(path, unitless_mm: float = 1.0) -> dict:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise Unreadable("file larger than 200 MB")
    original = path.read_bytes()
    converted = path.suffix.lower() == ".dwg"
    raw = _dwg_to_dxf(path) if converted else original
    binary = raw.startswith(BINARY_SIG)
    insunits, section, entity_records, blocks = 0, None, [], {}
    block = None
    for r in _records(_decode(raw)):
        if r.kind == "SECTION":
            section = r.first(2, "").strip()
            if section == "HEADER":
                variable = None
                for code, value in r.data:
                    if code == 9:
                        variable = value.strip()
                    elif variable == "$INSUNITS" and code == 70:
                        insunits = int(value.strip())
            continue
        if r.kind == "ENDSEC":
            section = None
        elif section == "ENTITIES":
            entity_records.append(r)
        elif section == "BLOCKS":
            if r.kind == "BLOCK":
                block = (r.first(2, "").strip(), (r.num(10), r.num(20)), [])
            elif r.kind == "ENDBLK" and block:
                blocks[block[0]] = (block[1], _group(block[2]))
                block = None
            elif block:
                block[2].append(r)
    expander = _Expander(blocks)
    expander.walk(_group(entity_records))
    if not expander.out:
        if binary:
            raise Unreadable(f"{path.name}: this binary DXF decoded to "
                             f"{sum(1 for _ in _records(_decode(raw)))} group pairs and no drawing entities")
        raise Unreadable(f"{path.name}: no readable entities (is this an ASCII DXF?)")
    scale = INSUNITS_TO_MM.get(insunits)
    assumed = scale is None
    scale = scale or unitless_mm
    for e in expander.out:
        e["pts"] = [(p[0] * scale, p[1] * scale) for p in e["pts"]]
        if "center" in e:
            e["center"] = (e["center"][0] * scale, e["center"][1] * scale)
        for key in ("r", "width", "depth"):
            if key in e:
                e[key] *= scale
    # An annotation is a measurement of the same drawing, so it is in the same unit as the
    # geometry: a number left in the file's own units next to walls in millimetres is the
    # dimension reading 5000 on a wall that is 5 m long.
    for a in expander.annotations:
        a["pts"] = [(p[0] * scale, p[1] * scale) for p in a.get("pts") or []]
        if "center" in a:
            a["center"] = (a["center"][0] * scale, a["center"][1] * scale)
        if a.get("measurement") is not None:
            a["measurement"] *= scale
        if a.get("area") is not None:
            a["area"] *= scale * scale
    drawing = {"file": path.name, "sha256": hashlib.sha256(original).hexdigest(), "insunits": insunits,
               "units_assumed": assumed, "scale_mm": scale, "entities": expander.out, "exit_code": EXIT_READ,
               "unsupported": dict(sorted(expander.unsupported.items())),
               # A DWG is decoded by dwg2dxf first, so these are the converter's records, not the
               # DWG container's: the container declares no per-type count of its own.
               "records": records_of_text(_decode(raw)) if converted else None,
               "records_source": (f"converted DXF from dwg2dxf ({_converter_version(shutil.which('dwg2dxf') or 'dwg2dxf')})"
                                  if converted else "the file itself")}
    # The pure reader answers every drawing, binary included. ezdxf is asked afterwards, and
    # only to add what the pure reader cannot say - the number a DIMENSION states, a HATCH's
    # area - never to answer in its place: the reader that lost four INSERTs must not be the
    # one that decides what a binary drawing holds.
    if expander.annotations:
        # Only a drawing that has them carries the key: an ASCII drawing without annotations
        # answers exactly as it did before, which the byte-for-byte guard pins.
        drawing["annotations"] = expander.annotations
    # ezdxf costs a second reader's start-up on every binary file, so it is asked only when
    # the pure reader saw an annotation it could not build: with nothing missing there is
    # nothing for it to add, and a drawing should cost one reader, not two.
    gaps = any(k in ("DIMENSION", "HATCH", "LEADER") for k in drawing["unsupported"])
    return _with_annotations(path, drawing, unitless_mm) if binary and gaps else drawing


def _with_annotations(path, drawing: dict, unitless_mm: float = 1.0) -> dict:
    """ezdxf as enrichment, after the pure reader has answered.

    Missing, slow or failing, the pure answer stands unchanged: an optional reader that is not
    installed is not a reason to lose a drawing, and one that answers less is not a reason to
    take shapes away. Only `annotations` and `annotations_reader` are added.
    """
    try:
        rich = read_dxf_with_ezdxf(path, unitless_mm)
    except DxfError:
        return drawing
    annotations = rich.get("annotations") or []
    if not annotations or drawing.get("annotations"):
        return drawing
    drawing["annotations"] = annotations
    drawing["annotations_reader"] = rich.get("reader") or "ezdxf"
    # Whatever the pure reader counted as unread and ezdxf has now read is no longer unread:
    # the count says what the page could not show, not what one reader could not.
    left = dict(drawing.get("unsupported") or {})
    for a in annotations:
        kind = str(a.get("type", "")).upper()
        if kind in left:
            left[kind] -= 1
            if left[kind] <= 0:
                left.pop(kind)
    drawing["unsupported"] = dict(sorted(left.items()))
    return drawing


def read_dxf_with_ezdxf(path, unitless_mm: float = 1.0) -> dict:
    """The MIT reader (ezdxf) in its own process, for what the pure reader refuses.

    Reached today for binary DXF only. The record carries the same keys as
    `read_dxf`, plus `annotations` (each DIMENSION's measured value, each HATCH's
    boundary and area, each LEADER's points), `reader` and the reader's own version,
    so no caller can mistake which reader answered.
    """
    path = Path(path)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "record.json"
        worker = Path(__file__).resolve().with_name("ezdxf_worker.py")
        try:
            done = subprocess.run([sys.executable, str(worker), "--file", str(path), "--out", str(out),
                                   "--unitless-mm", str(unitless_mm)],
                                  capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise ReaderTimedOut(f"the ezdxf reader did not finish in 300 s: {exc}") from exc
        if not out.exists():
            raise ReaderFailed(f"the ezdxf reader exited {done.returncode} and wrote no record: "
                               f"{(done.stderr or '').strip()[:300]}")
        record = json.loads(out.read_text(encoding="utf-8"))
    code = record.get("exit_code")
    if code == EXIT_MISSING:
        raise ReaderMissing(record.get("reason") or "ezdxf is not installed")
    if code not in (EXIT_READ, EXIT_PARTIAL):
        raise ReaderFailed(record.get("reason") or f"the ezdxf reader exited {code}")
    record["reader"] = "ezdxf"
    return record


def summarize(drawing: dict) -> dict:
    layers, kinds = {}, {}
    for e in drawing["entities"]:
        layers[e["layer"]] = layers.get(e["layer"], 0) + 1
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    return {k: drawing[k] for k in ("file", "sha256", "insunits", "units_assumed", "scale_mm", "unsupported")} | {
        "entity_count": len(drawing["entities"]), "layers": dict(sorted(layers.items())), "types": kinds}
