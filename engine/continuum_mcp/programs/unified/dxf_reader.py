# SPDX-License-Identifier: GPL-3.0-or-later
"""ASCII DXF reader with no third-party packages.

Handles LINE, LWPOLYLINE/POLYLINE (with bulges), CIRCLE, ARC, ELLIPSE, SPLINE
(approximated), TEXT, MTEXT, ATTRIB and INSERT (nested blocks, scale, rotation,
arrays, mirrored extrusion). Anything else is COUNTED in `unsupported`, never
silently dropped. DWG is handed to LibreDWG's `dwg2dxf` when it is on PATH.
"""
from __future__ import annotations

import hashlib
import os
import io
import struct
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

INSUNITS_TO_MM = {1: 25.4, 2: 304.8, 3: 1609344.0, 4: 1.0, 5: 10.0, 6: 1000.0, 7: 1000000.0,
                  9: 0.0254, 10: 914.4, 13: 0.001, 14: 100.0, 15: 10000.0, 16: 100000.0,
                  # US survey units (AutoCAD 2017+), common in American site and civil files
                  21: 304.8006096, 22: 25.4000508, 23: 914.4018288, 24: 1609347.2186944}
MAX_BYTES = 200 * 1024 * 1024
#: A memory guard, not a limit on what a drawing may contain: this machine holds about a
#: million primitives, so a drawing that expands past the guard is refused by name instead of
#: taking the process down with it. Raise it with READER_MAX_ENTITIES on a machine with more
#: memory. A cap in the code refused a real city map, and a refusal is not a reading.
MAX_ENTITIES = int(os.environ.get("READER_MAX_ENTITIES") or 600_000)
MAX_DEPTH = 8
#: No ceiling on hatch lines. There was one - 5,000 for the drawing and 1,500 for a hatch - and
#: it stopped generation at a round number in silence: a section of concrete came out with 5,000
#: of its fill lines and nothing said so. His rule is that nothing in this code caps a count, so
#: the ceiling is gone and the count is reported instead. What a pattern asks for is what the
#: file says; if that ever costs too much, the cost is measured and answered, not truncated.
#: A DXF record type: the value that follows group code 0 (LINE, LWPOLYLINE, INSERT ...).
_RECORD_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
from ...reader.handles import child_handle  # noqa: E402 - the one generator, shared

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


def _layer_of(r, parent: str = "") -> str:
    """The layer a record belongs to: its own, unless it says 0 - which means "the layer of
    whatever placed me".

    One rule, asked in one place. A record that took the walker's layer instead of its own put
    all 560 dimensions of a real drawing on a name the file never wrote, so the sheet carried a
    layer nobody could hide and the layer list carried an empty name that does not exist.
    """
    own = (r.first(8, "0") or "").strip()
    if own and own != "0":
        return own
    return parent or own or "0"


def _apply(m, p):
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


def _clean_text(s: str) -> str:
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)
    # AutoCAD writes the symbols a font cannot hold as %% codes, in either case: %%p is the
    # plus-or-minus of a level marker, %%d the degree of an angle, %%c a diameter. A reader that
    # only matched the lower-case forms put "%%P0.000" on the sheet instead of "+/-0.000" and
    # every level on the drawing lost its sign.
    s = re.sub(r"%%[cC]", "Ø", s)
    s = re.sub(r"%%[dD]", "°", s)
    s = re.sub(r"%%[pP]", "±", s)
    s = s.replace("%%%", "%")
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
    """Group-code pairs, read as a stream.

    `text.splitlines()` is a list of every line in the file: on an 80 MB DXF that is 9.7
    million line objects, about half a gigabyte before a single record is built, and it is
    what put a 14 MB DWG over a 2 GB machine's head. The lines are read one at a time here
    instead - the same records, without the copy of the file that was only ever a means to
    them.
    """
    stream = io.StringIO(text)
    number = 0
    current = None
    pending = None
    pending_value = None
    while True:
        code_line = pending if pending is not None else stream.readline()
        pending = None
        if not code_line:
            break
        value_line = pending_value if pending_value is not None else stream.readline()
        pending_value = None
        if not value_line:
            break
        number += 2
        try:
            code = int(code_line.strip())
        except ValueError:
            # A converter can leave a stray fragment where a group code belongs: LibreDWG
            # writes GEODATA xdata as JSON on some city maps, so a DXF it produced carries
            # `... "False_Northing",0.0],PAR ...` in the middle of a record. One fragment
            # must not cost the whole drawing. It is kept as a MALFORMED record - so the
            # ledger counts it instead of hiding it - and the stream re-synchronises on the
            # next line that is a group code. No copy of the file is made: the reader keeps
            # its one-line-at-a-time memory profile.
            if current is not None:
                yield current
                current = None
            fragment = [code_line.strip()[:80]]
            if value_line.strip() == "0":
                # The fragment was one line: the line already read is the next record's group
                # code, so the stream is aligned again and nothing else is lost.
                following = stream.readline()
                if following and _RECORD_TYPE.fullmatch(following.strip()):
                    record = _Record("MALFORMED")
                    record.data.append((999, code_line.strip()[:300]))
                    yield record
                    pending = value_line
                    pending_value = following
                    continue
                fragment.append(value_line.strip()[:80])
            else:
                fragment.append(value_line.strip()[:80])
            while True:
                probe = stream.readline()
                if not probe:
                    break
                if probe.strip() != "0":
                    fragment.append(probe.strip()[:80])
                    continue
                # A record starts with group code 0 and an alphabetic type: that pair is the
                # only place the stream can be picked up again without guessing.
                following = stream.readline()
                if not following:
                    break
                if _RECORD_TYPE.fullmatch(following.strip()):
                    pending = probe
                    pending_value = following
                    break
                fragment.append(probe.strip()[:80])
                fragment.append(following.strip()[:80])
            record = _Record("MALFORMED")
            record.data.append((999, " ".join(fragment)[:300]))
            yield record
            continue
        value = value_line.rstrip("\r\n")
        if code == 0:
            if current is not None:
                yield current
            current = _Record(value.strip())
        elif current is not None:
            current.data.append((code, value))
    if current is not None:
        yield current


def _group_stream(records):
    """`_group`, one record at a time.

    The list version holds every record of the ENTITIES section in memory beside the
    primitives they become. Nothing needs them after they are read, so they are handed on as
    they are decoded: the same attachment of VERTEX/ATTRIB children to their parent, without
    the second copy of the drawing.
    """
    pending = None
    for r in records:
        if pending is not None:
            if r.kind in ("VERTEX", "ATTRIB"):
                pending.children.append(r)
                continue
            if r.kind == "SEQEND":
                yield pending
                pending = None
                continue
            # The next entity is not this one's child: the parent is complete now, and only
            # now - a primitive built before its vertices and attributes were attached is a
            # polyline with no shape and a block reference with no text (16 of them on 26-3).
            yield pending
            pending = None
        if r.kind == "POLYLINE" or (r.kind == "INSERT" and r.first(66, "0").strip() == "1"):
            pending = r
            continue
        yield r
    if pending is not None:
        yield pending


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
        # An arc keeps its own circle: a ring of arcs is how a curved wall is drawn, and a
        # reader that keeps only the points cannot tell a ring from a dozen short polylines.
        return {**base, "type": "poly", "arc": True, "pts": [mx(p) for p in _arc_points(cx, cy, radius, start, sweep)],
                "center": mx((cx, cy)), "r": radius, "start_angle": math.degrees(start),
                "end_angle": math.degrees(end)}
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
    if k == "POINT":
        return {**base, "type": "point", "pts": [(r.num(10), r.num(20))]}
    if k == "ATTDEF":
        # A field definition carries a default (1), a prompt (3) and a tag (2). The prompt is
        # what the program asks the draughtsman, never what the drawing shows: an empty default
        # is an empty field, and putting the prompt on the sheet would invent text.
        point = (r.num(10), r.num(20))
        return {**base, "type": "text", "pts": [point],
                "text": _clean_text((r.first(1, "") or "").strip()),
                "height": r.num(40, 0.0), "rotation": r.num(50, 0.0),
                "attdef": True, "tag": (r.first(2, "") or "").strip()}
    if k == "SOLID" or k == "TRACE":
        # A filled quadrilateral: four corners, the fourth repeated when the record is a triangle.
        points = [(r.num(10), r.num(20)), (r.num(11), r.num(21)), (r.num(12), r.num(22)), (r.num(13), r.num(23))]
        if points[2] == points[3]:
            points = points[:3]
        # A SOLID written with one point has no shape: drawing it would put a phantom triangle
        # at the origin, and returning it quietly would leave it in neither the model nor the
        # ledger. It is refused here, so the reader names it as unsupported instead.
        if len({tuple(round(v, 6) for v in p) for p in points}) < 3:
            return None
        return {**base, "type": "poly", "pts": [mx(p) for p in points], "closed": True, "solid": True}
    if k == "LEADER":
        points, x = [], None
        for code, value in r.data:
            if code == 10:
                x = float(value)
            elif code == 20 and x is not None:
                points.append((x, float(value))); x = None
        if len(points) < 2:
            return None
        return {**base, "type": "poly", "pts": [mx(p) for p in points]}
    if k == "HATCH":
        # A hatch's boundary is what it covers. The record starts with the hatch's own elevation
        # point (10/20 before the path count) - reading that as a vertex put a phantom corner at
        # the drawing's origin and stretched the sheet to it. The boundary starts after the path
        # count (91) and each path's vertex count (93); everything after the seed points (98) is
        # fill, not outline.
        from ...reader import hatch as hatch_module

        info = hatch_module.parse(r.data)
        loop = max(info["loops"], key=len) if info["loops"] else []
        if len(loop) < 3:
            return None
        return {**base, "type": "poly", "pts": [mx(p) for p in loop], "closed": True,
                "fill": True, "pattern": info["name"], "solid": info["solid"]}
    if k == "VIEWPORT":
        # A viewport is a window cut in the sheet: where it sits on the paper, how big it is,
        # and what part of the model it shows. Without those numbers a sheet cannot be drawn at
        # its own scale, which is how a 1:1000 sheet ends up drawn as a tiny model.
        paper_height = r.num(41, 0.0)
        model_height = r.num(45, 0.0)
        return {**base, "type": "viewport", "pts": [(r.num(10), r.num(20))], "closed": True,
                "paper_center_mm": [r.num(10), r.num(20)],
                "paper_width_mm": r.num(40, 0.0), "paper_height_mm": paper_height,
                "model_view_center_mm": [r.num(12), r.num(22)],
                "model_view_height_mm": model_height,
                "custom_scale_paper_to_model": (paper_height / model_height) if model_height else None,
                "view_twist_deg": r.num(51, 0.0),
                "clipping_boundary": (r.first(340, "") or "").strip() or None,
                "viewport_id": int(r.num(69, 0)),
                "owner": (r.first(330, "") or "").strip() or None,
                "frozen_layer_count": sum(1 for code, _ in r.data if code == 331)}
    if k in ("TEXT", "ATTRIB", "MTEXT"):
        raw = "".join(v for c, v in r.data if c in (3, 1)) if k == "MTEXT" else r.first(1, "")
        # A text has two points in DXF: where its baseline starts (10) and where it is aligned
        # (11). When 72/73/74 name an alignment, 11 is the one that says where the text sits,
        # and it is the one used here; the other is kept on the primitive so a comparison with
        # a reader that anchors on 10 can be reconciled instead of argued about. On 26-3 the
        # difference is 1,497 mm on 22 legend texts.
        insertion = (r.num(10), r.num(20))
        point = insertion
        aligned = None
        if k != "MTEXT" and r.first(11) is not None and (int(r.num(72)) or int(r.num(73) or r.num(74))):
            point = (r.num(11), r.num(21))
            aligned = point
        text = _clean_text(raw)
        if not text:
            # A TEXT or ATTRIB that carries no value is a field the drawing left blank. It was
            # read; calling it unread put 72 records in the unsupported column and said nothing
            # about the drawing. It is kept, marked empty, and the sheet draws nothing for it.
            if k in ("TEXT", "ATTRIB", "MTEXT"):
                return {**base, "type": "text", "pts": [point if k == "MTEXT" else mx(point)],
                        "text": "", "empty": True, "height": r.num(40, 0.0),
                        "rotation": r.num(50, 0.0), "insertion_pt": list(mx(insertion))}
            return None
        prim = {**base, "type": "text", "pts": [point if k == "MTEXT" else mx(point)], "text": text,
                "height": r.num(40, 0.0), "rotation": r.num(50, 0.0),
                "insertion_pt": list(mx(insertion))}
        if aligned is not None:
            prim["align_pt"] = list(mx(aligned))
        return prim
    return None


class _Expander:
    def __init__(self, blocks, by_handle=None):
        self.blocks = blocks
        self.by_handle = by_handle or {}
        self.out = []
        self.unsupported = {}
        # A count of unread records by type says a drawing has 87 problems; naming the records
        # says which 87. Every unread record is kept here with its handle.
        self.unsupported_records = []
        self.ignored = {}
        self.read_by_kind = {}
        # No `capped`: there is no budget, so a counter that could only ever read zero would be
        # a reassurance that cannot fail. What is counted instead is what actually happened to
        # every boundary - it drew its pattern, or it is a solid fill - and the two are checked
        # against the total at the end of the read.
        self.hatch_counts = {"boundaries": 0, "lines_generated": 0,
                             "patterned": 0, "solid": 0}
        # The boundary of every hatch, kept as a region rather than only as the lines its pattern
        # puts inside it. The lines are the pattern; the boundary is the area the drawing fills,
        # and that area is the only thing that can say which element the fill belongs to. It is
        # not emitted as a primitive: the sheet draws the pattern, and a boundary drawn on top
        # of it would be a line the drawing does not have.
        self.hatch_regions = []
        self._extents = {}
        self.max_depth = 0          # how deep block references were expanded
        self.expanded = 0           # block references expanded
        self.block_names = set()    # the blocks that were expanded
        self.layer_changes = 0      # records whose layer came from the insert, not from them
        self.attribs = 0            # attribute values drawn as the text they are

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
            # Measuring a block's extent is not placing it: the layer rule belongs to the walk
            # that draws the drawing, and there is no insert layer here to apply.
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

    def _block_layer(self, entity, insert_layer):
        """A record on layer 0 inside a block takes the layer of the INSERT that placed it.

        This is the DXF rule, and it is the difference between reading a drawing's content on
        the layer it was drawn for and reading it all on layer 0. Every time it changes a
        record's layer it is counted, so the rule is a number in the answer, not a habit.
        """
        if entity is not None and insert_layer and (entity.get("layer") or "0") == "0":
            entity["layer"] = insert_layer
            self.layer_changes += 1
        return entity

    def emit(self, entity):
        if MAX_ENTITIES and len(self.out) >= MAX_ENTITIES:
            raise DxfError(f"drawing expands to more than {MAX_ENTITIES} entities "
                           f"(raise READER_MAX_ENTITIES on a machine with more memory)")
        self.out.append(entity)

    def walk(self, records, transform=IDENTITY, parent="", layer="", depth=0):
        for r in records:
            if r.first(67, "0").strip() == "1":
                # Paper space is the sheet: the title block, the notes, the height the drawing
                # declares ("7 m clear"), and the axis marks drawn on the sheet's own border.
                # Only a VIEWPORT is a copy of the model rather than part of the drawing, and
                # only that is left out - with its reason written down. Everything else is the
                # drawing and goes in the model, marked as living on the sheet.
                # A viewport is read now: it is the window that gives the sheet its scale.
                # It is never a wall, a room or a solid - it is a window.
                # A sheet's own hatching and its block references are drawing, not noise: the
                # title block is an INSERT, the legend's fill is a HATCH, and routing them
                # through the flat primitive reader counted every one of them as unread.
                before = len(self.out)
                if r.kind == "HATCH":
                    self.hatch(r, transform, parent, layer)
                elif r.kind == "INSERT":
                    self.read_by_kind["INSERT"] = self.read_by_kind.get("INSERT", 0) + 1
                    self.insert(r, transform, parent, layer, depth)
                else:
                    e = self._block_layer(_primitive(r), layer)
                    if e is not None:
                        self.read_by_kind[r.kind] = self.read_by_kind.get(r.kind, 0) + 1
                        self.emit(e)
                for prim in self.out[before:]:
                    prim["space"] = "paper"
                if len(self.out) > before or r.kind in ("HATCH", "INSERT"):
                    continue
                self.unsupported[r.kind] = self.unsupported.get(r.kind, 0) + 1
                self.unsupported_records.append({"kind": r.kind, "handle": r.first(5, "").strip()})
                continue
            if r.kind == "HATCH":
                self.hatch(r, transform, parent, layer)
                continue
            if r.kind == "INSERT":
                self.read_by_kind["INSERT"] = self.read_by_kind.get("INSERT", 0) + 1
                self.insert(r, transform, parent, layer, depth)
                continue
            if r.kind == "DIMENSION":
                # A dimension is drawn by the anonymous block it names: the extension lines, the
                # dimension line, the arrows and the measurement text are all in there. Drawing
                # the block is drawing the dimension, and its text is the number on the sheet.
                name = (r.first(2, "") or "").strip()
                if name and name in self.blocks:
                    # The anonymous block of a dimension is drawn in world coordinates, so it is
                    # walked with the current transform and never with an INSERT matrix (a
                    # dimension's group 70 is its type and 71 its text attachment, not an array).
                    base_point, records = self.blocks[name]
                    handle = child_handle(parent, r.first(5, "").strip() or f"d{len(self.out)}")
                    # The block draws the dimension, so it is walked on the dimension's own
                    # layer: the record and the shapes it draws must agree, or hiding the
                    # layer removes the record and leaves the drawing on the sheet.
                    self.walk(records, transform, handle, _layer_of(r, layer), depth + 1)
                    # The block draws the dimension; the record holds what it measures. Group 42
                    # is the measurement itself, 13/14 the two points it runs between, 10/20 the
                    # point on the dimension line, 1 the text when it is overridden and 70 the
                    # type. Keeping only the block lost the number and the two points, so a chain
                    # of dimensions could not be read at all.
                    first = (r.num(13), r.num(23))
                    second = (r.num(14), r.num(24))
                    if not any(first) and not any(second):
                        first = (r.num(10), r.num(20))
                        second = (r.num(11), r.num(21))
                    self.out.append({
                        "type": "dimension", "handle": handle, "layer": _layer_of(r, layer),
                        # Not a shape: the block above draws this dimension, and this record
                        # only holds what it measures. Counting it as an undrawn primitive made
                        # the status line say "560 dimensions not drawn" about a sheet that had
                        # every one of them on it.
                        "represented_by_children": True,
                        "parent": parent, "space": "paper" if r.first(67, "0").strip() == "1" else "model",
                        "pts": [_apply(transform, first), _apply(transform, second)],
                        "measure": r.num(42, 0.0),
                        "dim_line": list(_apply(transform, (r.num(10), r.num(20)))),
                        "dim_type": int(r.num(70, 0)) & 7,
                        "text": _clean_text(r.first(1, "") or ""),
                        "block": name,
                    })
                    # One dimension, however many lines and one text its block draws: the count
                    # a reader compares is dimensions, not the pieces of one.
                    self.read_by_kind["DIMENSION"] = self.read_by_kind.get("DIMENSION", 0) + 1
                    continue
                self.unsupported["DIMENSION"] = self.unsupported.get("DIMENSION", 0) + 1
                self.unsupported_records.append({"kind": "DIMENSION",
                                                 "handle": r.first(5, "").strip()})
                continue
            e = self._block_layer(_primitive(r), layer)
            if e is None:
                self.unsupported[r.kind] = self.unsupported.get(r.kind, 0) + 1
                self.unsupported_records.append({"kind": r.kind, "handle": r.first(5, "").strip()})
                continue
            self.read_by_kind[r.kind] = self.read_by_kind.get(r.kind, 0) + 1
            if parent:
                e["pts"] = [_apply(transform, p) for p in e["pts"]]
                if "center" in e:
                    e["center"] = _apply(transform, e["center"])
                    e["r"] *= math.hypot(transform[0], transform[1])
                if e["layer"] == "0":
                    e["layer"] = layer
                e["handle"] = child_handle(parent, e["handle"] or len(self.out))
                e["parent"] = parent
            elif not e["handle"]:
                e["handle"] = "g" + hashlib.sha1(repr((e["type"], e["pts"])).encode()).hexdigest()[:10]
            self.emit(e)

    def _inline_loop(self, record):
        """The record's own vertex pairs, as one loop, when the path reader cannot follow them."""
        pairs, pending = [], None
        seen_first = False
        for code, value in record.data:
            if code == 10:
                if pending is not None:
                    continue
                if not seen_first:
                    # The first 10/20 of a HATCH is its elevation point, not a vertex. The skip
                    # has to end at that point's own 20: left standing, it swallowed every later
                    # 10 as well, so this fallback answered an empty list for every record it
                    # was written for - a rescue that could never fire.
                    seen_first = True
                    pending = "skip"
                    continue
                pending = float(value)
            elif code == 20:
                if pending == "skip":
                    pending = None
                elif pending is not None:
                    pairs.append((pending, float(value)))
                    pending = None
        return [pairs] if len(pairs) >= 3 else []

    def _referenced_loops(self, record):
        """Boundary loops built from the entities a hatch points at."""
        loops, current = [], []
        for code, value in record.data:
            if code != 330:
                continue
            target = self.by_handle.get((value or "").strip().upper())
            if target is None:
                continue
            points = []
            if target.kind in ("LINE", "LWPOLYLINE", "POLYLINE"):
                xs = [float(v) for c, v in target.data if c == 10]
                ys = [float(v) for c, v in target.data if c == 20]
                points = list(zip(xs, ys))
            elif target.kind == "CIRCLE" and target.num(40):
                cx, cy, radius = target.num(10), target.num(20), target.num(40)
                points = [(cx + radius * math.cos(step * math.pi / 12),
                           cy + radius * math.sin(step * math.pi / 12)) for step in range(24)]
            if not points:
                continue
            closed = target.kind == "CIRCLE" or target.first(70, "0").strip() in ("1", "129")
            if current and (target.kind == "LINE" or closed):
                if len(current) >= 3:
                    loops.append(current)
                current = []
            current.extend(points)
            if closed and len(current) >= 3:
                loops.append(current)
                current = []
        if len(current) >= 3:
            loops.append(current)
        return loops

    def hatch(self, r, transform, parent, layer):
        """A hatch becomes the lines its pattern puts inside its boundary."""
        from ...reader import hatch as hatch_module

        info = hatch_module.parse(r.data)
        loops = [[_apply(transform, point) for point in loop]
                 for loop in info["loops"] if len(loop) >= 3]
        if not loops:
            # A hatch can name its boundary instead of carrying it: the record holds the
            # handles of the entities that enclose the fill. Those hatches read as nothing -
            # 51 of the 138 in one drawing - and the fills vanished from the sheet. The named
            # entities are read into a loop here, in the order the record lists them.
            loops = [[_apply(transform, point) for point in loop]
                     for loop in self._referenced_loops(r) if len(loop) >= 3]
        if not loops:
            # The last resort: the record's own vertex pairs. A boundary written as 10/20 with
            # a second pair of 11/21 per vertex stops the path reader at the first 11, so a
            # hatch with a perfectly good inline boundary read as nothing at all. The first
            # 10/20 is the hatch's elevation point, not a vertex, and is skipped.
            loops = [[_apply(transform, point) for point in loop]
                     for loop in self._inline_loop(r) if len(loop) >= 3]
        # The hatch's own name for itself. A record with no handle still has to own its fill:
        # a line with no owner is a line no element can ever claim, and 56 of them on 26-3 were
        # exactly that - hatches written without a handle, whose lines and whose region were
        # both left nameless and could not be matched to each other.
        owner_key = r.first(5, "") or f"hatch@{len(self.hatch_regions) + 1}"
        # The hatch's own name says where it lives: a fill inside a block is named by its
        # block, and its lines and its boundary are named by the fill.
        hatch_name = child_handle(parent, owner_key)
        base = {"layer": _layer_of(r, layer), "closed": True,
                "handle": r.first(5, "") or "", "parent": parent,
                "pattern": info["name"], "solid": info["solid"],
                "pattern_scale": info["scale"], "pattern_angle": info["angle_deg"],
                "hatch_owner": owner_key}
        self.read_by_kind["HATCH"] = self.read_by_kind.get("HATCH", 0) + 1
        self.hatch_counts["boundaries"] += len(loops)
        lines = []
        # Counted per boundary, which is a loop: one hatch record can carry several loops, and
        # counting records against loops is the mismatch the invariant below caught on its first
        # run - 254 boundaries against 258 records, a difference that was never four lost fills.
        if info["solid"]:
            self.hatch_counts["solid"] += len(loops)
        elif loops:
            self.hatch_counts["patterned"] += len(loops)
            lines = hatch_module.generate(loops, info["pattern_lines"], info["scale"],
                                          info["angle_deg"], info["double"])
            for index, segment in enumerate(lines):
                self.emit({**base, "type": "hatch_line", "closed": False,
                           "pts": [tuple(segment[0]), tuple(segment[1])],
                           # The hatch that generated this line. It is the one owner the file
                           # states: the pattern was computed from this boundary, so a line is
                           # inside this area and no other without a single geometric test.
                           "hatch": hatch_name,
                           "handle": child_handle(hatch_name, f"h{index}")})
            self.hatch_counts["lines_generated"] += len(lines)
        # The region itself, kept whether or not the pattern produced lines: a solid fill emits
        # a poly below, a patterned one used to emit nothing but its lines, and the area - the
        # only thing that can say what the fill belongs to - was thrown away.
        self.hatch_regions.append({
            "handle": owner_key, "layer": base["layer"], "parent": parent,
            "space": "paper" if layer == "paper" else "model",
            "loops": [list(loop) for loop in loops],
            "pattern": info["name"], "solid": bool(info["solid"]),
            "lines": len(lines) if not info["solid"] else 0})
        if lines:
            return
        for index, loop in enumerate(loops):
            self.emit({**base, "type": "poly", "pts": loop, "fill": bool(info["solid"]),
                       "handle": child_handle(hatch_name, f"b{index}")})

    def insert(self, r, transform, parent, layer, depth):
        # A block stands for something - a room, a door, a window type - and what it stands for
        # is in the ATTRIB children the grouping attached to this INSERT. Reading them is the
        # difference between "18 rooms" and "18 rooms called what".
        attributes = {}
        for child in getattr(r, "children", None) or ():
            if child.kind == "ATTRIB":
                tag = (child.first(2, "") or "").strip()
                value = _clean_text(child.first(1, "") or "")
                if tag:
                    attributes[tag] = value
                self.read_by_kind["ATTRIB"] = self.read_by_kind.get("ATTRIB", 0) + 1
                # An ATTRIB is text on the sheet: the title block's project name, the drawing
                # number, the scale. Keeping it only as a key on the INSERT left every one of
                # them out of the drawing, so a title block arrived empty. It is placed with
                # the insert's matrix but stays on its OWN layer - the attribute was written
                # on that layer, and moving it to the insert's would move it between sheets.
                if True:
                    # An ATTRIB with no value is a field the drawing left blank. It is still an
                    # entity on the sheet, so it is counted; it draws nothing, and says so.
                    self.attribs += 1
                    placed = _apply(transform, (child.num(10), child.num(20)))
                    self.emit({"type": "text", "layer": _layer_of(child, layer),
                               "handle": child_handle(parent, f"A{self.attribs}"),
                               "parent": parent, "pts": [placed], "text": value,
                               "height": child.num(40, 0.0) or None,
                               "rotation": child.num(50, 0.0),
                               "attrib_tag": tag, "attrib_of": (r.first(5, "") or "").strip(),
                               "empty": not value})
        name = r.first(2, "").strip()
        self.expanded += 1
        self.block_names.add(name)
        self.max_depth = max(self.max_depth, depth + 1)
        base, records = self.blocks.get(name, ((0.0, 0.0), []))
        own_layer = r.first(8, "0").strip()
        if own_layer == "0" and layer:
            own_layer = layer
            self.layer_changes += 1
        handle = child_handle(parent, r.first(5, "").strip() or f"i{len(self.out)}")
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
                key = child_handle(handle, "", index=f"{row},{column}") if rows * columns > 1 else handle
                self.emit({"type": "insert", "name": name, "layer": own_layer, "handle": key,
                           "closed": False, "parent": parent, "attributes": dict(attributes),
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
    stream = io.StringIO(text)
    for code_line in stream:
        value_line = stream.readline()
        if not value_line:
            break
        code, value = code_line.strip(), value_line.strip()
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


#: The codepages a DXF header can declare, by the name AutoCAD writes in $DWGCODEPAGE.
CODEPAGES = {
    "ANSI_1250": "cp1250", "ANSI_1251": "cp1251", "ANSI_1252": "cp1252",
    "ANSI_1253": "cp1253", "ANSI_1254": "cp1254", "ANSI_1255": "cp1255",
    "ANSI_1256": "cp1256", "ANSI_1257": "cp1257", "ANSI_1258": "cp1258",
    "ANSI_874": "cp874", "ANSI_932": "cp932", "ANSI_936": "gbk",
    "ANSI_949": "cp949", "ANSI_950": "cp950", "DOS437": "cp437",
    "DOS850": "cp850", "DOS852": "cp852", "DOS866": "cp866",
    "UTF8": "utf-8", "UTF-8": "utf-8",
}


def declared_codepage(raw: bytes) -> str | None:
    """The codepage the file itself declares, or None when it declares none."""
    head = raw[:400000]
    marker = b"$DWGCODEPAGE"
    at = head.find(marker)
    if at < 0:
        return None
    lines = head[at:at + 200].split(b"\r\n")
    for index, line in enumerate(lines[:-2]):
        if line.strip() == marker and lines[index + 1].strip() == b"3":
            return lines[index + 2].strip().decode("ascii", "replace") or None
    return None


def decode_with_name(raw: bytes) -> tuple[str, str]:
    """The file's text, and the decoder that produced it.

    Every non-UTF-8 drawing used to be decoded as cp1256 - "older Arabic drawings" - and that
    is a guess applied to every file: 26-3 declares ANSI_1252 and its Vietnamese "NGÀY THÁNG"
    arrived as "NGہY THءNG", Arabic letters standing in for Vietnamese ones. Text decoded into
    the wrong alphabet reads as text, which is worse than text left unread, because nothing on
    the page says it is wrong.

    So the decoder comes from the file: UTF-8 when the bytes are UTF-8, else the codepage the
    header declares, and only when it declares none is the AutoCAD default - cp1252 - used. The
    name travels with the answer so a wrong alphabet can be seen rather than guessed at.
    """
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    declared = (declared_codepage(raw) or "").upper()
    encoding = CODEPAGES.get(declared, "cp1252")
    return raw.decode(encoding, errors="replace"), encoding


def _decode(raw: bytes) -> str:
    return decode_with_name(raw)[0]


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


def _converter() -> str | None:
    """Where dwg2dxf is: the copy that ships beside the program, then the person's own PATH.

    The bundled copy is looked for at `dwg\dwg2dxf.exe` under the program's own directory, because
    that is where the payload puts it - an ordinary person installs the program and opens a DWG,
    and a converter that is only on PATH is a converter they do not have. The order is: this
    program's own `dwg` folder, the folder the local runtime downloaded into, then PATH, which is
    how a person who installed LibreDWG themselves keeps working exactly as before.
    """
    for folder in (Path.cwd() / "dwg", Path.cwd().parent / "dwg"):
        for name in ("dwg2dxf.exe", "dwg2dxf"):
            candidate = folder / name
            if candidate.is_file():
                return str(candidate)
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
    # `shutil.which` appends PATHEXT on Windows only, and a PATH entry can carry the name with
    # the extension on any system, so both spellings are asked for.
    found = shutil.which("dwg2dxf") or shutil.which("dwg2dxf.exe")
    # never a copy in the working folder, which is wherever the drawings came from
    if found and Path(found).resolve().parent == Path.cwd().resolve():
        return None
    return found


def _entities_written_into_blocks(path: Path) -> int:
    """Records sitting in the BLOCKS section before the first BLOCK: a malformed file's leftovers.

    A DXF draws nothing outside ENTITIES and BLOCK..ENDBLK pairs. LibreDWG 0.13.3 writes the model
    space's entities into the BLOCKS section with no BLOCK record around them and leaves ENTITIES
    empty - `eval-04.dxf` is 5.6 MB of that - and the reader then has no entity to place. Counting
    them turns "no readable entities (is this an ASCII DXF?)" into the actual defect, with its
    number, so the file can be named instead of guessed at.
    """
    try:
        text = path.read_bytes()
    except OSError:
        return 0
    start = text.find(b"BLOCKS")
    if start < 0:
        return 0
    end = text.find(b"ENDSEC", start)
    section = text[start:end if end > 0 else len(text)]
    first_block = re.search(rb"(?:\r?\n)\s*0\s*(?:\r?\n)\s*BLOCK\s*(?:\r?\n)", section)
    # no BLOCK record at all: everything the section carries is loose
    ahead = section[:first_block.start()] if first_block else section
    return len(re.findall(rb"(?:\r?\n)\s*0\s*(?:\r?\n)\s*[A-Z][A-Z0-9_]*", ahead))


def _dwg2dxf_path() -> str | None:
    """Where dwg2dxf is: the packaged LibreDWG first, then the person's own PATH.

    The packaged copy is the one the product downloaded and verified against a pinned hash
    (`local_runtime/libredwg.py`). PATH is honoured second, so a person who installed LibreDWG
    themselves keeps working exactly as before. This lookup was lost when the reader was merged -
    the file went back to `shutil.which` alone - so a packaged install was ignored and a DWG read
    failed with "needs dwg2dxf on PATH" while the program sat in the tools folder.
    """
    return _converter()


def _dwg_to_dxf(path: Path) -> bytes:
    tool = _dwg2dxf_path()
    if not tool:
        raise ReaderMissing("DWG needs LibreDWG's dwg2dxf: neither the program's own "
                            "dwg\\dwg2dxf.exe nor a dwg2dxf on PATH was found "
                            "(or save the drawing as ASCII DXF)")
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


BINARY_DXF_SENTINEL = b"AutoCAD Binary DXF\r\n\x1a\x00"


def _binary_value_type(code: int) -> str:
    """Which value type a binary DXF group code carries.

    Binary DXF is the same group stream as ASCII DXF with the code and its value in bytes; the
    type of the value is decided by the code's range, and this table is that decision.
    """
    if 0 <= code <= 9:
        return "string"
    if 10 <= code <= 59:
        return "double"
    if 60 <= code <= 79:
        return "int16"
    if 90 <= code <= 99:
        return "int32"
    if 100 <= code <= 105:
        return "string"
    if 110 <= code <= 149:
        return "double"
    if 160 <= code <= 169:
        return "int64"
    if 170 <= code <= 179:
        return "int16"
    if 210 <= code <= 239:
        return "double"
    if 270 <= code <= 289:
        return "int16"
    if 290 <= code <= 299:
        return "byte"
    if 300 <= code <= 369:
        return "string"
    if 370 <= code <= 389:
        return "int16"
    if 390 <= code <= 399:
        return "string"
    if 400 <= code <= 409:
        return "int16"
    if 410 <= code <= 419:
        return "string"
    if 420 <= code <= 429:
        return "int32"
    if 430 <= code <= 439:
        return "string"
    if 440 <= code <= 449:
        return "int32"
    if 450 <= code <= 459:
        return "int32"
    if 460 <= code <= 469:
        return "double"
    if 470 <= code <= 479:
        return "string"
    if code == 999:
        return "string"
    if 1000 <= code <= 1009:
        return "string"
    if 1010 <= code <= 1059:
        return "double"
    if 1060 <= code <= 1070:
        return "int16"
    if code == 1071:
        return "int32"
    return "string"


def binary_to_ascii(data: bytes) -> str:
    """Binary DXF bytes -> the ASCII group stream the rest of this reader already reads.

    A binary DXF is not a different format: it is the same groups, written as bytes rather than
    lines, and refusing it refused three of Amr's own files. The conversion keeps every record
    in order and changes nothing about their meaning, so the reader that reads ASCII reads the
    result, with no second implementation to disagree with the first.
    """
    if not data.startswith(BINARY_DXF_SENTINEL):
        raise Unreadable("not a binary DXF: the sentinel is missing")
    out = []
    # Some writers pad after the sentinel, and some write the group code as two bytes rather
    # than one: the stream is found from the first record it must carry - code 0, value SECTION
    # - instead of being assumed to start at the sentinel's last byte. Getting this wrong does
    # not fail loudly; it reads every string as empty and reports a full drawing as having no
    # entities at all, which is exactly what it did before.
    head = data.find(b"SECTION", 0, 64)
    position = len(BINARY_DXF_SENTINEL)
    code_size = 1
    if head > 0:
        # Which width the codes are written in is decided by what follows the first record's
        # string, not by what precedes the code: the sentinel itself ends with 0x00, so a
        # one-byte stream has 00 00 there too and every narrow file was read as a wide one -
        # the drawing then came back with no entities at all. After the NUL that ends
        # "SECTION", a wide stream puts the next code's second byte, and that byte is 0x00
        # because no code in a section boundary is above 255.
        string_end = data.find(b"\x00", head)
        wide = (string_end > 0 and string_end + 2 < len(data)
                and data[string_end + 1] != 0x00 and data[string_end + 2] == 0x00)
        if wide:
            code_size = 2
            position = head - 2
        else:
            position = head - 1
    size = len(data)
    while position < size:
        if code_size == 2:
            if position + 2 > size:
                break
            code = int.from_bytes(data[position:position + 2], "little")
            position += 2
        else:
            code = data[position]
            position += 1
            if code == 255:
                if position + 2 > size:
                    break
                code = int.from_bytes(data[position:position + 2], "little")
                position += 2
        kind = _binary_value_type(code)
        if kind == "string":
            end = data.find(b"\x00", position)
            if end < 0:
                end = size
            value = data[position:end].decode("utf-8", errors="replace")
            # A line break inside a string would end the value early and turn the rest of the
            # record into group codes that do not exist. DXF carries a break as \P, never as a
            # newline, so one here is damage and becomes a space.
            value = value.replace("\r", " ").replace("\n", " ")
            position = end + 1
        elif kind == "double":
            if position + 8 > size:
                break
            value = repr(struct.unpack("<d", data[position:position + 8])[0])
            position += 8
        elif kind == "int16":
            if position + 2 > size:
                break
            value = str(struct.unpack("<h", data[position:position + 2])[0])
            position += 2
        elif kind == "int32":
            if position + 4 > size:
                break
            value = str(struct.unpack("<i", data[position:position + 4])[0])
            position += 4
        elif kind == "int64":
            if position + 8 > size:
                break
            value = str(struct.unpack("<q", data[position:position + 8])[0])
            position += 8
        else:
            if position + 1 > size:
                break
            value = str(data[position])
            position += 1
        out.append(f"{code}\n{value}\n")
    return "".join(out)


# What a drawing is drawn at, when the file does not say. 1.0 is not a reading of a file with
# no unit in it - it is the reader deciding millimetres on the file's behalf, and on SLAB.DWG
# that decision put a 60 x 36 metre sheet at 60 x 36 millimetres: 4,131 primitives drew, all
# 235 words fell under one pixel (text_height_mm 0.1, text_too_small 235 of 235), and the page
# came out 0 mm wide. So the unit is inferred from three independent measurements of the file
# itself, and the basis and the confidence travel with the answer. A stated unit still wins,
# and a file whose own numbers fit no unit keeps the caller's default instead of being forced
# into one on a coin toss.
_UNIT_CANDIDATES = ((1.0, "mm"), (1000.0, "m"), (10.0, "cm"), (25.4, "in"), (304.8, "ft"))


def _rect_module(entities):
    """The smallest repeated closed-rectangle side, in drawing units.

    A brick, a block, a tile and a column are the same shape on the page, and their size is
    the drawing's module: 200 x 400 mm on a structural drawing, 600 x 600 on a ceiling plan.
    Unlike the extents it does not change with how much of the site the sheet covers, so it is
    the measurement that tells metres from inches on a file that states neither.
    """
    sizes = []
    for e in entities:
        if e.get("type") != "poly" or not e.get("closed"):
            continue
        pts = e.get("pts") or ()
        if len(pts) not in (4, 5):
            continue
        ring = pts[:4]
        short = min(math.hypot(ring[(i + 1) % 4][0] - ring[i][0],
                               ring[(i + 1) % 4][1] - ring[i][1]) for i in range(4))
        if short > 0:
            sizes.append(short)
    if len(sizes) < 20:
        return None
    sizes.sort()
    # The fifth-percentile size, not the smallest one: a single hairline rectangle is an
    # artefact, and dozens of the same size are a module.
    return sizes[max(0, len(sizes) // 20)]


def _infer_units(entities, extents, fallback):
    """The file's unit, read from the file, with the basis and the confidence that chose it."""
    lo = extents.get("extmin") or [None, None]
    hi = extents.get("extmax") or [None, None]
    span = None
    if None not in lo and None not in hi:
        span = max(abs(hi[0] - lo[0]), abs(hi[1] - lo[1])) or None
    heights = sorted(h for h in (e.get("height") or 0.0
                                 for e in entities if e.get("type") == "text") if h)
    text = heights[len(heights) // 2] if heights else None
    module = _rect_module(entities)
    # Each check asks the same question of a different part of the file: is the drawing this
    # big in this unit? A building or a sheet spans 200 mm to 3 km; a model's text stands 30 mm
    # to 5 m; a brick, block or column module is 30 mm to 1,200 mm. A unit has to satisfy the
    # checks it has evidence for - at least two - and beat every other unit outright.
    checks = (("extent", span, 200.0, 3000000.0),
              ("text", text, 30.0, 5000.0),
              ("module", module, 150.0, 1200.0))
    scored = []
    for scale, name in _UNIT_CANDIDATES:
        passed, notes = [], []
        for key, value, low, high in checks:
            if value is None:
                continue
            mm = value * scale
            if low <= mm <= high:
                passed.append(key)
            notes.append(f"{key}={mm:.4g}mm")
        scored.append((len(passed), scale, name, passed, notes))
    scored.sort(key=lambda s: s[0], reverse=True)
    best = scored[0]
    if best[0] < 2 or (len(scored) > 1 and scored[1][0] == best[0]):
        basis = "; ".join(f"{name} would make {', '.join(notes)}"
                          for _, _, name, _, notes in scored)
        return fallback, f"no unit fits the file's own numbers - {basis}", "low"
    _, scale, name, passed, notes = best
    basis = (f"{name} from the file's own numbers: {', '.join(notes)}"
             f" - {len(passed)} of {len(notes)} checks agree ({', '.join(passed)})")
    return scale, basis, "high" if best[0] == len(best[4]) else "medium"


def read_dxf(path, unitless_mm: float = 1.0, progress: str = "") -> dict:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise Unreadable("file larger than 200 MB")
    original = path.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    converted = path.suffix.lower() == ".dwg"
    raw = _dwg_to_dxf(path) if converted else original
    binary = raw.startswith(BINARY_DXF_SENTINEL)
    if binary:
        # Three of the drawings on the drive are binary DXF. Refusing them is refusing a file
        # the program it came from writes by default, so the bytes are turned into the same
        # group stream the ASCII reader already understands.
        raw = binary_to_ascii(raw).encode("utf-8")
    # The bytes are not needed once they are text: a 14 MB DWG is an 80 MB DXF and a 230 MB
    # string, and holding all three at once is what a 2 GB machine cannot do. The record
    # counts are taken in the one pass that reads them, instead of decoding the whole file a
    # second time for the count.
    text, text_decoder = decode_with_name(raw)
    del raw, original
    counted = {} if converted else None
    structural = {"BLOCK", "ENDBLK", "SECTION", "ENDSEC", "EOF", "TABLE", "ENDTAB", "CLASS"}
    insunits, section, blocks = 0, None, {}
    extents = {}
    # What a file carries and what it draws are two different numbers, and a count that
    # conflates them reads as loss. A block definition is a stencil: its records are defined,
    # not placed. Only an INSERT in ENTITIES puts one on the drawing, and those are counted
    # here so that "8,156 LINE records, 287 read" has an answer instead of an accusation.
    inserts_placed = 0
    definition_entities = 0
    entity_kinds = {"LINE", "LWPOLYLINE", "POLYLINE", "VERTEX", "ARC", "CIRCLE", "SOLID",
                    "POINT", "INSERT", "MTEXT", "TEXT", "HATCH", "DIMENSION", "LEADER",
                    "SPLINE", "ELLIPSE", "ATTDEF", "ATTRIB", "MLINE", "WIPEOUT", "3DFACE"}
    # Paper space is measured in paper units, and the drawing says which: $PLOTPAPERUNITS 0 is
    # inches, 1 is millimetres. It is a separate declaration from $INSUNITS because it is a
    # separate space, and it is what a sheet is drawn in.
    plot_paper_units = 1
    measurement = None
    block = None
    # A name defined twice overwrites: the later definition is the one an INSERT draws, and the
    # earlier one is gone from the table. That is legal DXF and it is also how a converter can
    # quietly drop half a drawing, so the collisions are counted with the records they cost.
    block_collisions = {}
    block_records_lost = 0
    # A definition that opens and never closes is not a definition: its records are a fragment,
    # and reading them as a block would invent content. The count is reported, the fragment is
    # dropped, and nothing is guessed from it.
    unterminated = 0
    names_from_group3 = 0
    names_from_block_record = 0
    # dwg2dxf --as r2000 writes a BLOCK record with no group 2 at all: the name is in the
    # BLOCK_RECORD table and the BLOCK points at it with 330. Without this lookup every block
    # in such a file is anonymous, every INSERT misses, and the whole drawing inside blocks is
    # lost - which is what 167 anonymous definitions and 379 unmatched inserts looked like.
    block_record_names = {}
    entities_by_handle = {}
    # Pass one: the header's units, the blocks, and (for a DWG) the converter's own record
    # counts. The blocks are what an INSERT is drawn by, so they have to be in hand before
    # the entities that reference them are read - and they are small next to the entities.
    # Every record the reader takes, counted and published: this is the phase that costs the
    # seconds on a 25,000-primitive drawing, and a page waiting on it can say how far in it is
    # instead of showing a blank canvas. The report is a file write every 2,000 records, which
    # is nothing next to reading them.
    seen_records = 0
    for r in _records(text):
        seen_records += 1
        if progress and seen_records % 2000 == 0:
            from ... import progress as progress_module
            progress_module.publish(progress, "read", count=seen_records,
                                    note="records of the file have been read")
        if r.kind == "SECTION":
            section = r.first(2, "").strip()
            if section == "HEADER":
                variable = None
                for code, value in r.data:
                    if code == 9:
                        variable = value.strip()
                    elif variable == "$INSUNITS" and code == 70:
                        insunits = int(value.strip())
                    elif variable == "$PLOTPAPERUNITS" and code == 70:
                        try:
                            plot_paper_units = int(value.strip())
                        except ValueError:
                            plot_paper_units = 1
                    elif variable in ("$EXTMIN", "$EXTMAX") and code in (10, 20):
                        # The drawing's own extents, as the header states them. They are the
                        # drawing's size; the primitives' bounding box is not, once a block is
                        # expanded at its own insertion point far from the origin - on 26-3 the
                        # header says 131,822.6 by 151,448.8 mm and the expanded primitives span
                        # 9,472,727, and the second number is where the blocks sit, not how big
                        # the drawing is.
                        slot = "extmin" if variable == "$EXTMIN" else "extmax"
                        pair = extents.setdefault(slot, [None, None])
                        pair[0 if code == 10 else 1] = float(value.strip())
                    elif variable == "$MEASUREMENT" and code == 70:
                        # $MEASUREMENT is the file's own statement about the system it was drawn
                        # in: 1 is metric, 0 is imperial. It is not a unit - metric could be
                        # metres or millimetres - but a metric drawing that declares no $INSUNITS
                        # is a millimetre drawing by every convention in the trade, and reading
                        # it as the wrong one puts a building at 1/1000 of its size. Only used
                        # when $INSUNITS says nothing; a stated unit always wins.
                        try:
                            measurement = int(value.strip())
                        except ValueError:
                            measurement = None
            continue
        if counted is not None and section in ("ENTITIES", "BLOCKS") and r.kind not in structural:
            counted[r.kind] = counted.get(r.kind, 0) + 1
        if section == "ENTITIES" and r.kind not in structural:
            entity_handle = (r.first(5, "") or "").strip().upper()
            if entity_handle:
                entities_by_handle[entity_handle] = r
        if section == "TABLES" and r.kind == "BLOCK_RECORD":
            record_handle = (r.first(5, "") or "").strip().upper()
            record_name = (r.first(2, "") or "").strip()
            if record_handle and record_name:
                block_record_names[record_handle] = record_name
            continue
        if r.kind == "ENDSEC":
            section = None
        elif section == "ENTITIES" and r.kind == "INSERT":
            inserts_placed += 1
        elif section == "BLOCKS":
            if r.kind == "BLOCK":
                if block is not None:
                    # A new definition started before the last one closed: the open one is a
                    # fragment and never becomes a block.
                    unterminated += 1
                name = (r.first(2, "") or "").strip()
                if not name:
                    # An anonymous block keeps its real name in group 3; group 2 is the name a
                    # program may assign, and a writer that leaves it empty is not a block with
                    # no name.
                    name = (r.first(3, "") or "").strip()
                    if name:
                        names_from_group3 += 1
                if not name:
                    owner = (r.first(330, "") or "").strip().upper()
                    name = block_record_names.get(owner, "")
                    if name:
                        names_from_block_record += 1
                block = (name, (r.num(10), r.num(20)), [])
            elif r.kind == "ENDBLK" and block:
                if block[0] in blocks:
                    block_collisions[block[0]] = block_collisions.get(block[0], 1) + 1
                    block_records_lost += len(blocks[block[0]][1])
                blocks[block[0]] = (block[1], _group(block[2]))
                block = None
            elif block:
                block[2].append(r)
                if r.kind in entity_kinds:
                    definition_entities += 1
                    # A hatch inside a block names its boundary with handles too, and those
                    # handles point at records that live in the block, not in ENTITIES. The map
                    # covers both so a fill inside a legend is not lost.
                    inner_handle = (r.first(5, "") or "").strip().upper()
                    if inner_handle:
                        entities_by_handle.setdefault(inner_handle, r)
    expander = _Expander(blocks, entities_by_handle)

    def entities():
        """The ENTITIES section, decoded as the expander asks for it."""
        inside = None
        for r in _records(text):
            if r.kind == "SECTION":
                inside = r.first(2, "").strip()
                continue
            if r.kind == "ENDSEC":
                inside = None
                continue
            if inside == "ENTITIES":
                yield r

    expander.walk(_group_stream(entities()))
    # A layout block is the sheet: the title block, the notes, the legend and the sheet's own
    # axis marks. It is never INSERTed, so the walk above never reaches it, and leaving it out
    # loses the paper space of every drawing whose sheet lives in a layout block rather than in
    # the ENTITIES section. Its records are walked as paper space, and a record already read
    # from ENTITIES (a handle seen twice) is not read again.
    read_layouts = _layouts(_records(text))
    seen_handles = {prim.get("handle") for prim in expander.out if prim.get("handle")}
    dropped_repeat_names: list[str] = []
    for block_name in sorted(blocks):
        if not block_name.startswith("*Paper_Space"):
            continue
        before = len(expander.out)
        expander.walk(list(blocks[block_name][1]))
        layout_name = next((entry["name"] for entry in (read_layouts or []) if entry["block"] == block_name), "")
        for prim in expander.out[before:]:
            prim["space"] = "paper"
            if layout_name:
                prim["layout"] = layout_name
        kept = []
        repeats = []
        for prim in expander.out[before:]:
            handle = prim.get("handle")
            if handle and handle in seen_handles:
                # A name that two elements answer to is not a duplicate: it is one element
                # that cannot be told from another. The skip is kept (the sheet is read
                # twice otherwise) but it is counted and named, because a silent skip is how
                # 18 elements of one drawing left the sheet without anyone seeing it.
                repeats.append(handle)
                continue
            if handle:
                seen_handles.add(handle)
            kept.append(prim)
        expander.out[before:] = kept
        if repeats:
            dropped_repeat_names.extend(repeats)

    # A sheet's viewports belong to that sheet: they are what gives it a scale. The fields are
    # copied onto the layout so a reader never has to join two lists to draw one sheet.
    paper_viewports = [prim for prim in expander.out if prim.get("type") == "viewport"]
    if len(read_layouts) == 1:
        for prim in paper_viewports:
            prim.setdefault("layout", read_layouts[0]["name"])
    # A viewport kept in the ENTITIES section still says which block owns it, and the block is
    # the sheet: that is how a viewport with no layout tag finds its sheet.
    owner_to_layout = {}
    for entry in read_layouts:
        if entry.get("block"):
            owner_to_layout[entry["block"]] = entry["name"]
    block_by_handle = {}
    for record in _records(text):
        if record.kind == "BLOCK_RECORD":
            block_by_handle[(record.first(5, "") or "").strip().upper()] = (record.first(2, "") or "").strip()
    for prim in paper_viewports:
        if prim.get("layout"):
            continue
        block_name = block_by_handle.get((prim.get("owner") or "").strip().upper(), "")
        if block_name in owner_to_layout:
            prim["layout"] = owner_to_layout[block_name]
    # Paper space kept in the ENTITIES section carries 67=1 and no layout name: the sheet it
    # belongs to is the layout whose block record owns the entity (330). On 26-3 that is the
    # whole of D01 - 433 items, its detail legend among them - which read as belonging to no
    # sheet at all, so the sheet looked empty and its legend looked unplaced.
    handle_owner = {}
    for record in _records(text):
        handle = (record.first(5, "") or "").strip().upper()
        owner = (record.first(330, "") or "").strip().upper()
        if handle and owner:
            handle_owner[handle] = owner
    # An INSERT carries the sheet; what it holds finds it through the insert, and an ATTRIB
    # through its own owner. Both chains are walked to the block record, and nothing is
    # guessed: an entity whose chain never reaches a layout stays on (no sheet).
    prim_layout = {}
    for prim in expander.out:
        if prim.get("layout"):
            handle = (prim.get("handle") or "").split("/")[0].strip().upper()
            if handle:
                prim_layout[handle] = prim["layout"]
    for _ in range(6):
        changed = False
        for prim in expander.out:
            if prim.get("layout") or prim.get("space") != "paper":
                continue
            # Two ways up: the entity's own owner chain, and the insert that placed it. A
            # block's entity is owned by the block record, which is not a sheet - the sheet is
            # the insert that stands on it - so the parent has to be walked as well.
            starts = [(prim.get("handle") or "").split("/")[0].strip().upper(),
                      (prim.get("parent") or "").split("/")[0].strip().upper()]
            for handle in [h for h in starts if h]:
                for _step in range(6):
                    if not handle:
                        break
                    if handle in prim_layout:
                        prim["layout"] = prim_layout[handle]
                        break
                    block_name = block_by_handle.get(handle_owner.get(handle, ""), "")
                    if block_name in owner_to_layout:
                        prim["layout"] = owner_to_layout[block_name]
                        prim_layout[(prim.get("handle") or "").split("/")[0].strip().upper()] = prim["layout"]
                        break
                    handle = handle_owner.get(handle, "")
                if prim.get("layout"):
                    break
            if prim.get("layout"):
                changed = True
        if not changed:
            break
    by_layout = {}
    for prim in paper_viewports:
        by_layout.setdefault(prim.get("layout") or "", []).append({
            "paper_center_mm": prim.get("paper_center_mm"),
            "paper_width_mm": prim.get("paper_width_mm"),
            "paper_height_mm": prim.get("paper_height_mm"),
            "model_view_center_mm": prim.get("model_view_center_mm"),
            "model_view_height_mm": prim.get("model_view_height_mm"),
            "custom_scale_paper_to_model": prim.get("custom_scale_paper_to_model"),
            "view_twist_deg": prim.get("view_twist_deg"),
            "clipping_boundary": prim.get("clipping_boundary"),
            "viewport_id": prim.get("viewport_id"),
            "frozen_layer_count": prim.get("frozen_layer_count"),
        })
    for entry in read_layouts:
        entry["viewports"] = by_layout.get(entry["name"], [])

    # Blocks the drawing defines and never places: their records are defined, not drawn. They
    # are counted here from the decoder's own block table, so a record is never attributed to a
    # block by a second parser that could disagree with the one that read it.
    unused_blocks = {}
    for block_name, (_base, block_records) in blocks.items():
        if block_name in expander.block_names or block_name.startswith("*"):
            continue
        for record in block_records:
            unused_blocks[record.kind] = unused_blocks.get(record.kind, 0) + 1
    if not expander.out:
        if converted:
            # A DWG that converts to a DXF with an empty ENTITIES section is not an empty
            # drawing: LibreDWG writes a large file, exits 0, and hands over nothing, while
            # dwgread reads tens of thousands of objects from the same bytes. Calling that an
            # empty file hides a converter failure behind a drawing that looks blank.
            raise Unreadable(f"{path.name}: the converter produced a DXF with no entities in "
                             "ENTITIES - converter_loss, not an empty drawing")
        loose = _entities_written_into_blocks(path)
        if loose:
            raise Unreadable(
                f"{path.name}: ENTITIES is empty and {loose} entities are written straight into "
                "the BLOCKS section, ahead of the first BLOCK record: the file is malformed, so "
                "the entities it draws belong to no model space (LibreDWG 0.13.3 writes DXF this "
                "way). Re-save the drawing with a CAD program, or read the DWG it came from")
        raise Unreadable(f"{path.name}: no readable entities (is this an ASCII DXF?)")
    scale = INSUNITS_TO_MM.get(insunits)
    assumed = scale is None
    if scale is None and measurement == 1:
        # No $INSUNITS, but the file says it is metric: millimetres, and the reason is recorded
        # rather than left as an assumption with no source.
        scale = 1.0
        units_basis, units_confidence = "$MEASUREMENT says metric, so millimetres", "medium"
    units_inferred = False
    if scale is None:
        scale, units_basis, units_confidence = _infer_units(expander.out, extents, unitless_mm)
        # Whether the number came from the file's own measurements or from the caller's default:
        # the page prints the difference, and a rule that reads as a measurement is the one thing
        # a size on the screen must never be.
        units_inferred = units_confidence != "low"
    elif not assumed:
        units_basis, units_confidence = f"$INSUNITS={insunits} states it", "high"
    scale = scale or unitless_mm
    # A sheet is not drawn in the model's unit. Paper space is already in paper units (mm for
    # $PLOTPAPERUNITS=1), and multiplying it by the model scale a second time put a 1,643 mm
    # title block at 1,643,863 mm, 1000x too big, while the layout's own viewports stayed in
    # paper millimetres at 1,293-1,399. The sheet and its windows then could not be drawn in one
    # space and the title block fell off the page. The two spaces are converted separately, and
    # both factors are reported so the next reader never has to guess which one a number used.
    paper_scale = 25.4 if plot_paper_units == 0 else 1.0
    for e in expander.out:
        factor = paper_scale if e.get("space") == "paper" else scale
        e["pts"] = [(p[0] * factor, p[1] * factor) for p in e["pts"]]
        if "center" in e:
            e["center"] = (e["center"][0] * factor, e["center"][1] * factor)
        # Group 42 of a DIMENSION is the number the drawing states, and it is not in the model's
        # unit: it carries the dimension's own scale factor (DIMLFAC), so scaling it again
        # multiplied it by 1000. It is kept as stated and the drawn distance is what is measured.
        for key in ("r", "width", "depth", "height"):
            if key in e:
                e[key] *= factor
        for key in ("insertion_pt", "align_pt", "dim_line"):
            if key in e:
                e[key] = [e[key][0] * factor, e[key][1] * factor]
    # The invariant, checked rather than printed: every boundary the reader found either drew
    # its pattern or is a solid fill. A boundary in neither is a fill that went missing, and the
    # read refuses with the two numbers instead of handing back a model that quietly lost one.
    counted_boundaries = expander.hatch_counts["patterned"] + expander.hatch_counts["solid"]
    if counted_boundaries != expander.hatch_counts["boundaries"]:
        # The reader's own refusal type, imported here because this module is loaded before the
        # reader package is, and a refusal has to travel as a refusal.
        from ...reader.drawing import Refusal
        raise Refusal(
            "hatch_boundaries_lost",
            f"{expander.hatch_counts['boundaries']} hatch boundaries were read, and "
            f"{expander.hatch_counts['patterned']} drew their pattern plus "
            f"{expander.hatch_counts['solid']} solid fills make {counted_boundaries}: "
            f"{expander.hatch_counts['boundaries'] - counted_boundaries} boundaries are "
            "neither, so their fills are missing from the model")
    return {"file": path.name, "sha256": digest, "insunits": insunits, "binary": binary,
            "measurement": measurement, "units_assumed": assumed, "scale_mm": scale,
            "units_basis": units_basis, "units_confidence": units_confidence,
            "units_inferred": units_inferred,
            "extmin": extents.get("extmin"), "extmax": extents.get("extmax"),
            "paper_scale_mm": paper_scale,
            "plot_paper_units": plot_paper_units,
            "entities": expander.out, "exit_code": EXIT_READ,
            "unsupported": dict(sorted(expander.unsupported.items())),
            "unsupported_records": list(expander.unsupported_records),
            "ignored": dict(sorted(expander.ignored.items())),
            "read_by_kind": dict(sorted(expander.read_by_kind.items())),
            "block_names": sorted(expander.block_names),
            # A paper-space record whose name was already on the sheet is skipped, and the
            # count and the names travel with the read: a skip nobody can see is how 18
            # elements of one drawing left the sheet without a word.
            "dropped_repeat_handles": len(dropped_repeat_names),
            "dropped_repeat_names": dropped_repeat_names,
            "layouts": read_layouts,
            "hatch": {"boundaries": expander.hatch_counts["boundaries"],
                      "lines_generated": expander.hatch_counts["lines_generated"],
                      # Every boundary either drew its pattern or is a solid fill, and the
                      # two are checked against the total below. A boundary that is neither is
                      # a defect, not a number to print.
                      "patterned": expander.hatch_counts["patterned"],
                      "solid": expander.hatch_counts["solid"],
                      # The fills that are on the printed sheet, not in the building: counted
                      # here because the model's own primitive list drops paper space, and a
                      # total that leaves them out does not reconcile with the file.
                      "lines_on_sheet": sum(1 for e in expander.out
                                            if e.get("type") == "hatch_line"
                                            and (e.get("space") or "") == "paper"),
                      # The area under every pattern, in the drawing's own units, one record per
                      # hatch: the only thing that can say which element a fill belongs to.
                      "regions": [{"handle": r["handle"], "layer": r["layer"],
                                   "space": r["space"], "pattern": r["pattern"],
                                   "solid": r["solid"], "lines": r["lines"],
                                   "loops": [[(p[0] * (paper_scale if r["space"] == "paper" else scale),
                                               p[1] * (paper_scale if r["space"] == "paper" else scale))
                                              for p in loop] for loop in r["loops"]]}
                                  for r in expander.hatch_regions]},
            "unused_block_records": dict(sorted(unused_blocks.items(), key=lambda kv: -kv[1])),
            # A DWG is decoded by dwg2dxf first, so these are the converter's records, not the
            # DWG container's: the container declares no per-type count of its own.
            "records": dict(sorted(counted.items())) if counted is not None else None,
            "text_decoder": text_decoder,
            "records_source": (f"converted DXF from dwg2dxf ({_converter_version(_converter() or 'dwg2dxf')})"
                               if converted else "the file itself"),
            "expansion": {"max_depth": expander.max_depth, "blocks_expanded": expander.expanded,
                          "distinct_blocks": len(expander.block_names)},
            # The block table in numbers: what is defined, what those definitions hold, what
            # the drawing actually places, and what was drawn from them.
            "blocks": {"definitions": len(blocks),
                       "definition_records": sum(len(records) for _base, records in blocks.values()),
                       "definition_entities": definition_entities,
                       "inserts_placed": inserts_placed,
                       "expanded": expander.expanded,
                       "expanded_distinct": len(expander.block_names),
                       "unused_records": sum(unused_blocks.values()),
                       # The rule that put block content on the insert's layer, and how often
                       # it changed a record's layer.
                       "layer_rule": "insert_layer",
                       "layer_changes": expander.layer_changes,
                       # Names defined more than once, worst first, and the records the
                       # overwritten definitions held.
                       "name_collisions": len(block_collisions),
                       # Definitions that opened and never closed, counted and dropped; and how
                       # many names came from group 3 because group 2 was empty.
                       "unterminated_definitions": unterminated,
                       "names_from_group3": names_from_group3,
                       "names_from_block_record": names_from_block_record,
                       "attribs_drawn": expander.attribs,
                       "collision_records_lost": block_records_lost,
                       "worst_collisions": [{"name": name, "copies": copies}
                                            for name, copies in
                                            sorted(block_collisions.items(),
                                                   key=lambda kv: -kv[1])[:5]]}}


def summarize(drawing: dict) -> dict:
    layers, kinds = {}, {}
    for e in drawing["entities"]:
        layers[e["layer"]] = layers.get(e["layer"], 0) + 1
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    return {k: drawing[k] for k in ("file", "sha256", "insunits", "units_assumed", "scale_mm",
                                    "units_basis", "units_confidence", "unsupported")} | {
        "entity_count": len(drawing["entities"]), "layers": dict(sorted(layers.items())), "types": kinds}


def _layouts(records) -> list:
    """The sheets: name, tab order, paper size, the block that holds their contents.

    A LAYOUT object writes its plot settings first and its own name and block last, so the name
    is the last code 1 and the block is the last code 330 - reading the first of either gives
    the plotter's name and the dictionary. The layout whose block is `*Model_Space` is not a
    sheet: it is the model, and it is left out.
    """
    records = list(records)
    block_names = {(record.first(5, "") or "").strip().upper(): (record.first(2, "") or "").strip()
                   for record in records if record.kind == "BLOCK_RECORD"}
    dictionary_names = {}
    for record in records:
        if record.kind != "DICTIONARY":
            continue
        pending = None
        for code, value in record.data:
            if code == 3:
                pending = value
            elif code in (350, 360) and pending:
                dictionary_names[str(value).strip().upper()] = pending
                pending = None
    found = []
    for record in records:
        if record.kind != "LAYOUT":
            continue
        handle = (record.first(5, "") or "").strip().upper()
        names = [value for code, value in record.data if code == 1 and value.strip()]
        blocks = [value for code, value in record.data if code == 330]
        name = names[-1].strip() if names else dictionary_names.get(handle, "")
        block = block_names.get((blocks[-1] or "").strip().upper(), "") if blocks else ""
        if block == "*Model_Space":
            continue
        try:
            taborder = int(float(record.first(70, "0") or 0))
        except (TypeError, ValueError):
            taborder = 0
        found.append({
            "name": name,
            "block": block,
            "taborder": taborder,
            "paper_size_name": (record.first(4, "") or "").strip(),
            "paper_width_mm": record.num(44, 0.0),
            "paper_height_mm": record.num(45, 0.0),
            "plot_paper_units": record.num(147, 0.0) or None,
            "coordinate_scale_to_mm": record.num(142, 0.0) or None,
            "plot_scale_numerator": record.num(143, 0.0) or None,
            "handle": handle,
            "viewports": [],
        })
    return found


def read_layer_table(path) -> dict:
    """The file's layer table: name -> colour, off, frozen, locked.

    A drawing can carry every layer switched off (a negative colour is how DXF says "off").
    A reader that honours that draws a blank sheet, so the state is reported here and the
    reader decides; it is never applied silently. Frozen layers are the same story: a
    frozen layer is a view setting, and a wall frozen in the file is still a wall.
    """
    path = Path(path)
    raw = _dwg_to_dxf(path) if path.suffix.lower() == ".dwg" else path.read_bytes()
    # The layer table is a section of the same file, so a binary file has to be turned into the
    # group stream here as well: reading the raw bytes a second way made the entity reader and
    # the layer reader disagree about which file they were looking at.
    if raw.startswith(BINARY_DXF_SENTINEL):
        raw = binary_to_ascii(raw).encode("utf-8")
    table, section, in_layers, current = {}, None, False, None
    for record in _records(_decode(raw)):
        if record.kind == "SECTION":
            section = record.first(2, "").strip()
            continue
        if record.kind == "ENDSEC":
            section, in_layers = None, False
            continue
        if section != "TABLES":
            continue
        if record.kind == "TABLE":
            in_layers = (record.first(2, "") or "").strip().upper() == "LAYER"
            continue
        if record.kind == "ENDTAB":
            in_layers = False
            continue
        if in_layers and record.kind == "LAYER":
            name = (record.first(2, "") or "").strip()
            try:
                colour = int(float(record.first(62, "7")))
            except (TypeError, ValueError):
                colour = 7
            try:
                flags = int(float(record.first(70, "0")))
            except (TypeError, ValueError):
                flags = 0
            try:
                lineweight = int(float(record.first(370, "-3")))
            except (TypeError, ValueError):
                lineweight = -3
            table[name] = {"color": colour, "off": colour < 0, "frozen": bool(flags & 1),
                           "locked": bool(flags & 4), "lineweight": lineweight}
    return table
