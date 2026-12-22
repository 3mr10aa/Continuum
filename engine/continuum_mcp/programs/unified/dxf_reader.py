# SPDX-License-Identifier: GPL-3.0-or-later
"""ASCII DXF reader with no third-party packages.

Handles LINE, LWPOLYLINE/POLYLINE (with bulges), CIRCLE, ARC, ELLIPSE, SPLINE
(approximated), TEXT, MTEXT, ATTRIB and INSERT (nested blocks, scale, rotation,
arrays, mirrored extrusion). Anything else is COUNTED in `unsupported`, never
silently dropped. DWG is handed to LibreDWG's `dwg2dxf` when it is on PATH.
"""
from __future__ import annotations

import hashlib
import math
import re
import shutil
import subprocess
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
    if k == "SOLID" or k == "TRACE":
        # A filled quadrilateral: four corners, the fourth repeated when the record is a triangle.
        points = [(r.num(10), r.num(20)), (r.num(11), r.num(21)), (r.num(12), r.num(22)), (r.num(13), r.num(23))]
        if points[2] == points[3]:
            points = points[:3]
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
        # A hatch's boundary is what it covers; its pattern lines and seed points are how it is
        # filled. Only the boundary is read, and the record is left as soon as the seed points
        # start (98) - reading past that mixes seed points into the outline and draws triangles
        # that are not in the drawing.
        points = []
        # The record opens with the hatch's elevation point - group 10/20 at the plane the
        # pattern is drawn on, which is (0,0) in almost every file. Read as a boundary vertex
        # it puts a corner of the hatch at the drawing's origin, and every frame that holds the
        # drawing then stretches to the origin too. It is a height, not a corner: skipped.
        seen_elevation = False
        for code, value in r.data:
            if code in (97, 98):
                break
            if code == 10:
                if not seen_elevation:
                    seen_elevation = True
                    continue
                points.append([float(value), None])
            elif code == 20 and points and points[-1][1] is None:
                points[-1][1] = float(value)
        points = [(p[0], p[1]) for p in points if p[1] is not None]
        if len(points) < 3:
            return None
        return {**base, "type": "poly", "pts": [mx(p) for p in points], "closed": True, "fill": True}
    if k in ("TEXT", "ATTRIB", "MTEXT"):
        raw = "".join(v for c, v in r.data if c in (3, 1)) if k == "MTEXT" else r.first(1, "")
        point = (r.num(10), r.num(20))
        if k != "MTEXT" and r.first(11) is not None and (int(r.num(72)) or int(r.num(73) or r.num(74))):
            point = (r.num(11), r.num(21))
        text = _clean_text(raw)
        if not text:
            return None
        return {**base, "type": "text", "pts": [point if k == "MTEXT" else mx(point)], "text": text,
                "height": r.num(40, 0.0), "rotation": r.num(50, 0.0)}
    return None


class _Expander:
    def __init__(self, blocks, include_paperspace=True):
        self.blocks = blocks
        self.include_paperspace = include_paperspace
        self._paper = False         # whether the record being walked sits on a sheet
        self.paperspace = 0         # entities read from paper space
        self.out = []
        self.unsupported = {}
        self._extents = {}
        self.max_depth = 0          # how deep block references were expanded
        self.expanded = 0           # block references expanded
        self.block_names = set()    # the blocks that were expanded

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
        # Which space the entity is drawn in travels with it: the sheet is drawn from both
        # spaces, and the building is built from the model space alone.
        entity["space"] = "paper" if self._paper else "model"
        self.out.append(entity)
        if self._paper:
            self.paperspace += 1

    def walk(self, records, transform=IDENTITY, parent="", layer="", depth=0, paper=False):
        for r in records:
            # Group 67 says which space a record is drawn in: 1 is a sheet, 0 is the model.
            # A printed sheet holds most of what a drawing shows - notes, the title block,
            # dimensions placed on the sheet - so both spaces are read by default, and the
            # count of what came from the sheet is kept so the two can be told apart.
            here_paper = paper or r.first(67, "0").strip() == "1"
            if here_paper and not self.include_paperspace:
                continue  # paper space, only when the caller asked for the model alone
            self._paper = here_paper
            if r.kind == "INSERT":
                self.insert(r, transform, parent, layer, depth, here_paper)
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
                    handle = r.first(5, "").strip() or f"d{len(self.out)}"
                    if parent:
                        handle = f"{parent}/{handle}"
                    self.walk(records, transform, handle, layer, depth + 1, here_paper)
                    continue
                self.unsupported["DIMENSION"] = self.unsupported.get("DIMENSION", 0) + 1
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
            self.emit(e)

    def insert(self, r, transform, parent, layer, depth, paper=False):
        name = r.first(2, "").strip()
        self.expanded += 1
        self.block_names.add(name)
        self.max_depth = max(self.max_depth, depth + 1)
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
                    self.walk(records, m, key, own_layer, depth + 1, paper)
        for attribute in r.children:
            self.walk([attribute], transform, parent, layer, depth, paper)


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


def _decode(raw: bytes) -> str:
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


def _dwg_to_dxf(path: Path) -> bytes:
    tool = shutil.which("dwg2dxf")
    if not tool:
        raise ReaderMissing("DWG needs LibreDWG's dwg2dxf on PATH (or save the drawing as ASCII DXF)")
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


def read_dxf(path, unitless_mm: float = 1.0, include_paperspace: bool = True) -> dict:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise Unreadable("file larger than 200 MB")
    original = path.read_bytes()
    converted = path.suffix.lower() == ".dwg"
    raw = _dwg_to_dxf(path) if converted else original
    if raw.startswith(b"AutoCAD Binary DXF"):
        raise Unreadable("binary DXF is not supported; save as ASCII DXF")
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
    expander = _Expander(blocks, include_paperspace=include_paperspace)
    expander.walk(_group(entity_records))
    if not expander.out:
        raise Unreadable(f"{path.name}: no readable entities (is this an ASCII DXF?)")
    scale = INSUNITS_TO_MM.get(insunits)
    assumed = scale is None
    scale = scale or unitless_mm
    for e in expander.out:
        e["pts"] = [(p[0] * scale, p[1] * scale) for p in e["pts"]]
        if "center" in e:
            e["center"] = (e["center"][0] * scale, e["center"][1] * scale)
        for key in ("r", "width", "depth", "height"):
            if key in e:
                e[key] *= scale
    # Four units, and each one keeps its own name. What the file holds is records; what the
    # blocks expand to is expanded; what the reader cut into drawable primitives is primitives;
    # and what a page puts on the screen is drawn. Comparing across the four is how a number
    # that is right reads as a number that is missing.
    records = len(entity_records) + sum(len(grouped) for (_, grouped) in blocks.values())
    not_drawn = dict(sorted(expander.unsupported.items()))
    return {"file": path.name, "sha256": hashlib.sha256(original).hexdigest(), "insunits": insunits,
            "read_counts": {"records": records,
                            "inserts": sum(1 for e in expander.out if e.get("type") == "insert"),
                            "expanded": len(expander.out) + sum(not_drawn.values()),
                            "primitives": len(expander.out),
                            "not_drawn": sum(not_drawn.values()),
                            "not_drawn_by_type": not_drawn},
            "include_paperspace": include_paperspace, "paperspace_entities": expander.paperspace,
            "units_assumed": assumed, "scale_mm": scale, "entities": expander.out, "exit_code": EXIT_READ,
            "unsupported": dict(sorted(expander.unsupported.items())),
            # A DWG is decoded by dwg2dxf first, so these are the converter's records, not the
            # DWG container's: the container declares no per-type count of its own.
            "records": records_of_text(_decode(raw)) if converted else None,
            "records_source": (f"converted DXF from dwg2dxf ({_converter_version(shutil.which('dwg2dxf') or 'dwg2dxf')})"
                               if converted else "the file itself"),
            "expansion": {"max_depth": expander.max_depth, "blocks_expanded": expander.expanded,
                          "distinct_blocks": len(expander.block_names)}}


def summarize(drawing: dict) -> dict:
    layers, kinds = {}, {}
    for e in drawing["entities"]:
        layers[e["layer"]] = layers.get(e["layer"], 0) + 1
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    return {k: drawing[k] for k in ("file", "sha256", "insunits", "units_assumed", "scale_mm", "unsupported")} | {
        "entity_count": len(drawing["entities"]), "layers": dict(sorted(layers.items())), "types": kinds}


def read_layer_table(path) -> dict:
    """The file's layer table: name -> colour, off, frozen, locked.

    A drawing can carry every layer switched off (a negative colour is how DXF says "off").
    A reader that honours that draws a blank sheet, so the state is reported here and the
    reader decides; it is never applied silently. Frozen layers are the same story: a
    frozen layer is a view setting, and a wall frozen in the file is still a wall.
    """
    path = Path(path)
    raw = _dwg_to_dxf(path) if path.suffix.lower() == ".dwg" else path.read_bytes()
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
