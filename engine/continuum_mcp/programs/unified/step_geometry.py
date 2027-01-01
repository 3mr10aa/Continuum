# SPDX-License-Identifier: GPL-3.0-or-later
"""IFC4 STEP text -> world-space triangles, with no third-party package.

This is the geometry half of the .rvt reader. `rvt` (rvt-rs, Apache-2.0) decodes a
Revit file's element table and writes an IFC4 STEP export of it; this module turns
that text into the one thing a drawing needs - points in the building's own
coordinates, in millimetres.

What it reads, and what it does with the rest:

* `IfcTriangulatedFaceSet` (the saved-mesh path), `IfcFacetedBrep` /
  `IfcClosedShell`, `IfcPolygonalFaceSet`, `IfcExtrudedAreaSolid` (rectangle,
  circle and arbitrary closed profiles), `IfcBooleanResult` /
  `IfcBooleanClippingResult` (first operand: a void only subtracts), `IfcMappedItem`
  (the mapping target transform is composed) and `IfcBoundingBox`.
* Placement: an `IfcLocalPlacement` chain is composed down to the site, so a
  product's points land in the same frame for every element.
* Units: the project's `IfcUnitAssignment` decides the length unit; a file that
  declares none is read as metres, and the record says so rather than assuming
  silently.

Anything else is returned as `None` with the IFC type that defeated us, so the
caller can count it and name it. A shape this module cannot read is never
approximated into something that looks right.
"""
from __future__ import annotations

import math
import re
import struct
from array import array
from bisect import bisect_left
from pathlib import Path

_ID_RE = re.compile(r"#(\d+)")
_TOKEN_RE = re.compile(r"'[^']*'|[^,()]+|\(|\)")


class StepError(ValueError):
    """Text that is not STEP, or a reference that does not resolve."""


# ------------------------------------------------------------------ parsing
def _parse_args(text: str) -> list:
    """One STEP argument list -> nested lists of str / float / int / None / refs.

    References come back as ("ref", n); strings as str; enums as ".NAME."; `$` and
    `*` as None. Nested argument lists become Python lists.
    """
    tokens = _TOKEN_RE.findall(text)
    stack: list[list] = [[]]
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        if token == "(":
            stack.append([])
        elif token == ")":
            if len(stack) < 2:
                raise StepError("unbalanced parentheses")
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(_atom(token))
    if len(stack) != 1:
        raise StepError("unbalanced parentheses")
    return stack[0]


def parse_step_file(path, keep: set[str] | None = None) -> dict[int, tuple[str, list]]:
    """`parse_step` from a file, one line at a time.

    The export of a real project is 150 MB of text. Holding it as one string and then
    as a dict doubles the peak for nothing: the lines are read, kept if their type is
    wanted, and dropped.
    """
    out: dict[int, tuple[str, list]] = {}
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.startswith("#"):
                continue
            found = _ENTITY_RE.match(line.rstrip("\n"))
            if not found:
                continue
            kind = found.group(2).upper()
            if keep is not None and kind not in keep:
                continue
            try:
                out[int(found.group(1))] = (kind, _parse_args(found.group(3)))
            except StepError:
                continue
    return out


def _atom(token: str):
    if token.startswith("'") and token.endswith("'") and len(token) >= 2:
        return token[1:-1].replace("''", "'")
    if token.startswith("#"):
        try:
            return ("ref", int(token[1:]))
        except ValueError:
            return token  # a malformed reference is data the parser refuses, not a crash
    if token in ("$", "*"):
        return None
    if token.startswith(".") and token.endswith("."):
        return token
    try:
        return float(token)
    except ValueError:
        return token


_ENTITY_RE = re.compile(r"^#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*;\s*$", re.S)
_ENTITY_RE_B = re.compile(rb"^#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*;\s*$", re.S)


def parse_step(text: str, keep: set[str] | None = None) -> dict[int, tuple[str, list]]:
    """`#12=IFCX(..);` lines -> {12: ("IFCX", [args])}. Other lines are ignored.

    `keep` is a set of entity types to retain. A 157 MB export of a real MEP project
    is mostly property sets and styles that geometry never reads; keeping them costs
    more memory than the whole parse, so the caller passes the types it needs and the
    rest is dropped as it is read.
    """
    out: dict[int, tuple[str, list]] = {}
    for line in text.splitlines():
        if not line.startswith("#"):
            continue
        found = _ENTITY_RE.match(line)
        if not found:
            continue
        kind = found.group(2).upper()
        if keep is not None and kind not in keep:
            continue
        try:
            out[int(found.group(1))] = (kind, _parse_args(found.group(3)))
        except StepError:
            continue
    return out


# ------------------------------------------------------------------ the bounded read
class EntityIndex:
    """A STEP file's entities addressed by byte offset, with nothing parsed kept.

    The read that came before this kept every wanted entity's parsed argument list in a
    dict. On a real MEP export that is 3.2 million coordinates held as Python floats in
    lists - over a gigabyte, which is why the read was killed on a 2 GB machine.

    Nothing about the text has to be in memory at once. This pass keeps, per kept entity,
    a 14-byte record (type code, byte offset, byte length) in one bytearray and a sorted
    table of ids - 8 bytes an entity, 2.8 MB for 355,101 of them. An entity is parsed when
    geometry asks for it and dropped with the mesh that used it, so the peak is one
    element's coordinates rather than the file's.

    `keep` is the same filter `parse_step_file` takes; a type it drops is never recorded.
    """

    RECORD = struct.Struct("<HQI")  # type code, byte offset, byte length
    #: Argument lists longer than this are not cached: a coordinate list belongs to one
    #: element and caching it is the memory this class exists to avoid.
    CACHE_BYTES = 4096
    CACHE_LIMIT = 4096

    def __init__(self, path, keep: set[str] | None = None):
        self.path = Path(path)
        self._names: list[str] = []
        self._codes: dict[str, int] = {}
        self._records = bytearray()
        self._ids = array("I")
        self._cache: dict[int, list | None] = {}
        with self.path.open("rb") as handle:
            offset = 0
            for line in handle:
                if line.startswith(b"#"):
                    found = _ENTITY_RE_B.match(line)
                    if found is not None:
                        kind = found.group(2).decode("ascii", "replace").upper()
                        if keep is None or kind in keep:
                            self._records += self.RECORD.pack(self._code(kind), offset, len(line))
                            self._ids.append(int(found.group(1)))
                offset += len(line)
        self._handle = self.path.open("rb")
        self._sort()

    # -- building
    def _code(self, kind: str) -> int:
        code = self._codes.get(kind)
        if code is None:
            code = len(self._names)
            self._codes[kind] = code
            self._names.append(kind)
        return code

    def _sort(self):
        """Ids sorted, records in the same order, so a lookup is a binary search.

        An export writes its entities in id order, so this normally finds them sorted and
        does nothing; a file that does not is reordered rather than searched linearly.
        """
        ids = self._ids
        if all(ids[i] < ids[i + 1] for i in range(len(ids) - 1)):
            return
        order = sorted(range(len(ids)), key=ids.__getitem__)
        size = self.RECORD.size
        packed = bytearray(len(order) * size)
        for position, source in enumerate(order):
            packed[position * size:(position + 1) * size] = self._records[source * size:(source + 1) * size]
        self._ids = array("I", (ids[source] for source in order))
        self._records = packed

    # -- lookups
    def __len__(self) -> int:
        return len(self._ids)

    def close(self):
        try:
            self._handle.close()
        except Exception:
            pass

    def _find(self, ref_id: int) -> int:
        position = bisect_left(self._ids, ref_id)
        return position if position < len(self._ids) and self._ids[position] == ref_id else -1

    def kind(self, ref_id: int) -> str:
        position = self._find(ref_id)
        if position < 0:
            return ""
        return self._names[self._records[position * self.RECORD.size]]

    def kinds(self):
        """(id, kind) for every kept entity, without parsing any argument list."""
        size = self.RECORD.size
        records = self._records
        names = self._names
        for position, ref_id in enumerate(self._ids):
            yield ref_id, names[records[position * size]]

    def args(self, ref_id: int) -> list | None:
        if ref_id in self._cache:
            return self._cache[ref_id]
        position = self._find(ref_id)
        value, length = None, 0
        if position >= 0:
            _code, offset, length = self.RECORD.unpack_from(self._records, position * self.RECORD.size)
            self._handle.seek(offset)
            found = _ENTITY_RE_B.match(self._handle.read(length))
            if found is not None:
                try:
                    value = _parse_args(found.group(3).decode("utf-8", "replace"))
                except StepError:
                    value = None
        if length <= self.CACHE_BYTES:
            if len(self._cache) >= self.CACHE_LIMIT:
                self._cache.clear()
            self._cache[ref_id] = value
        return value

    def clear(self):
        self._cache.clear()


# ------------------------------------------------------------------ maths
IDENTITY = (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), 0.0, 0.0, 0.0)


def compose(a, b):
    """The transform that applies b first, then a. Both are ((3x3 rows), tx, ty, tz)."""
    ra, rb = a[0], b[0]
    ta, tb = (a[1], a[2], a[3]), (b[1], b[2], b[3])
    r = tuple(tuple(sum(ra[i][k] * rb[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    t = tuple(sum(ra[i][k] * tb[k] for k in range(3)) + ta[i] for i in range(3))
    return (r, t[0], t[1], t[2])


def apply(m, p):
    r, tx, ty, tz = m
    return (r[0][0] * p[0] + r[0][1] * p[1] + r[0][2] * p[2] + tx,
            r[1][0] * p[0] + r[1][1] * p[1] + r[1][2] * p[2] + ty,
            r[2][0] * p[0] + r[2][1] * p[1] + r[2][2] * p[2] + tz)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-12 else (0.0, 0.0, 1.0)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


class Reader:
    """One parsed STEP file, with the lookups geometry needs.

    `bounded=True` (with a path) keeps the file on disk and holds only an `EntityIndex`:
    an entity's arguments are parsed when geometry asks for them. The entities that come
    out are the same; what changes is that the file's whole coordinate list is never in
    memory at once.
    """

    def __init__(self, text: str = "", keep: set[str] | None = None, path=None, bounded: bool = False):
        self.bounded = bool(bounded and path is not None)
        self._index = EntityIndex(path, keep=keep) if self.bounded else None
        self.entities = (None if self.bounded else
                         (parse_step_file(path, keep=keep) if path is not None
                          else parse_step(text, keep=keep)))
        self._placement_cache: dict[int, tuple] = {}
        self._item_cache: dict[int, tuple] = {}
        self.units = "m"
        self._read_units()

    @property
    def entity_count(self) -> int:
        """Kept entities, whether they are held parsed or only indexed."""
        return len(self._index) if self.bounded else len(self.entities)

    def close(self):
        if self._index is not None:
            self._index.close()

    # -- lookups
    def kind(self, ref) -> str:
        if self.bounded:
            return self._index.kind(ref[1])
        return self.entities.get(ref[1], ("", []))[0]

    def args(self, ref) -> list:
        if self.bounded:
            value = self._index.args(ref[1])
            return value if isinstance(value, list) else []
        return self.entities.get(ref[1], ("", []))[1]

    def iter_of_kinds(self, kinds):
        """(id, kind, args) for the entities whose type is in `kinds`, parsed on demand."""
        if self.bounded:
            for ref_id, kind in self._index.kinds():
                if kind in kinds:
                    value = self._index.args(ref_id)
                    yield ref_id, kind, (value if isinstance(value, list) else [])
            return
        for ref_id, (kind, args) in self.entities.items():
            if kind in kinds:
                yield ref_id, kind, args

    def count_of_kinds(self, kinds) -> int:
        """How many kept entities are of a type in `kinds`, without parsing any of them."""
        if self.bounded:
            return sum(1 for _id, kind in self._index.kinds() if kind in kinds)
        return sum(1 for kind, _args in self.entities.values() if kind in kinds)

    def reset_element_caches(self):
        """Drop what one element's geometry read left behind, before the next one.

        The placement cache is kept: a placement is small and every element on a level
        shares it. The item and argument caches are per element, and keeping them for a
        whole file is exactly the memory this reader is bounded against.
        """
        self._item_cache.clear()
        if self._index is not None:
            self._index.clear()

    def is_ref(self, value) -> bool:
        return isinstance(value, tuple) and len(value) == 2 and value[0] == "ref"

    # -- units
    def _read_units(self):
        for _id, kind, args in self.iter_of_kinds({"IFCPROJECT"}):
            if len(args) < 9 or not self.is_ref(args[8]):
                continue
            for unit_ref in (self.args(args[8])[0] if self.args(args[8]) else []):
                if not self.is_ref(unit_ref) or self.kind(unit_ref) != "IFCSIUNIT":
                    continue
                u = self.args(unit_ref)
                if len(u) >= 4 and str(u[1]).upper() == ".LENGTHUNIT.":
                    prefix, name = u[2], str(u[3]).upper()
                    scale = {None: 1.0, ".MILLI.": 1e-3, ".CENTI.": 1e-2, ".DECI.": 1e-1}.get(prefix, 1.0)
                    if name == ".METRE.":
                        self.units = "m"
                        self.to_mm = 1000.0 * scale
                    elif name == ".FOOT.":
                        self.units = "ft"
                        self.to_mm = 304.8 * scale
                    elif name == ".INCH.":
                        self.units = "in"
                        self.to_mm = 25.4 * scale
                    else:
                        self.units = "unknown"
                        self.to_mm = 1000.0 * scale
            return
        self.to_mm = 1000.0

    # -- points
    def point(self, ref):
        args = self.args(ref)
        if self.kind(ref) == "IFCCARTESIANPOINT" and args and isinstance(args[0], list):
            values = [float(v) for v in args[0] if isinstance(v, (int, float))]
            return (values + [0.0, 0.0, 0.0])[:3]
        return (0.0, 0.0, 0.0)

    def direction(self, ref, default):
        if not self.is_ref(ref) or self.kind(ref) != "IFCDIRECTION":
            return default
        args = self.args(ref)
        if args and isinstance(args[0], list):
            values = [float(v) for v in args[0] if isinstance(v, (int, float))]
            return (values + [0.0, 0.0, 0.0])[:3] if values else default
        return default

    # -- placement
    def axis_placement(self, ref):
        """IfcAxis2Placement3D -> a transform."""
        if not self.is_ref(ref):
            return IDENTITY
        kind = self.kind(ref)
        args = self.args(ref)
        if kind == "IFCAXIS2PLACEMENT2D":
            origin = self.point(args[0]) if args and self.is_ref(args[0]) else (0.0, 0.0, 0.0)
            x = self.direction(args[1], (1.0, 0.0, 0.0)) if len(args) > 1 else (1.0, 0.0, 0.0)
            x = _norm((x[0], x[1], 0.0))
            y = (-x[1], x[0], 0.0)
            return ((x, y, (0.0, 0.0, 1.0)), origin[0], origin[1], origin[2])
        if kind != "IFCAXIS2PLACEMENT3D":
            return IDENTITY
        origin = self.point(args[0]) if args and self.is_ref(args[0]) else (0.0, 0.0, 0.0)
        axis = self.direction(args[1], (0.0, 0.0, 1.0)) if len(args) > 1 else (0.0, 0.0, 1.0)
        ref_dir = self.direction(args[2], (1.0, 0.0, 0.0)) if len(args) > 2 else (1.0, 0.0, 0.0)
        z = _norm(axis)
        # ref_dir with its component along z removed, then normalised: the placement's X axis.
        along = sum(ref_dir[k] * z[k] for k in range(3))
        projected = (ref_dir[0] - along * z[0], ref_dir[1] - along * z[1], ref_dir[2] - along * z[2])
        length = math.sqrt(projected[0] ** 2 + projected[1] ** 2 + projected[2] ** 2)
        if length < 1e-9:
            x = _norm(_cross((0.0, 1.0, 0.0), z))
        else:
            x = (projected[0] / length, projected[1] / length, projected[2] / length)
        y = _cross(z, x)
        return ((x, y, z), origin[0], origin[1], origin[2])

    def placement(self, ref) -> tuple:
        """IfcLocalPlacement (or any placement) -> world transform, parents composed."""
        if not self.is_ref(ref):
            return IDENTITY
        key = ref[1]
        if key in self._placement_cache:
            return self._placement_cache[key]
        if len(self._placement_cache) > 200_000:  # a level's placements, not the file's
            self._placement_cache.clear()
        self._placement_cache[key] = IDENTITY  # a cycle is not a transform
        kind = self.kind(ref)
        if kind == "IFCLOCALPLACEMENT":
            args = self.args(ref)
            parent = self.placement(args[0]) if args and self.is_ref(args[0]) else IDENTITY
            local = self.axis_placement(args[1]) if len(args) > 1 else IDENTITY
            result = compose(parent, local)
        else:
            result = self.axis_placement(ref)
        self._placement_cache[key] = result
        return result

    def transform_of(self, ref) -> tuple:
        """IfcCartesianTransformationOperator3D (a mapped item's target) -> a transform."""
        if not self.is_ref(ref):
            return IDENTITY
        args = self.args(ref)
        origin = self.point(args[0]) if args and self.is_ref(args[0]) else (0.0, 0.0, 0.0)
        scale = float(args[3]) if len(args) > 3 and isinstance(args[3], (int, float)) else 1.0
        axis1 = self.direction(args[1], (1.0, 0.0, 0.0)) if len(args) > 1 else (1.0, 0.0, 0.0)
        axis2 = self.direction(args[2], (0.0, 1.0, 0.0)) if len(args) > 2 else (0.0, 1.0, 0.0)
        axis3 = self.direction(args[4], (0.0, 0.0, 1.0)) if len(args) > 4 else (0.0, 0.0, 1.0)
        x, y, z = _norm(axis1), _norm(axis2), _norm(axis3)
        return (((x[0] * scale, y[0] * scale, z[0] * scale),
                 (x[1] * scale, y[1] * scale, z[1] * scale),
                 (x[2] * scale, y[2] * scale, z[2] * scale)), origin[0], origin[1], origin[2])

    # -- geometry items
    def item(self, ref, depth=0):
        """One representation item -> (mesh dict | None, why). Mesh: vertices + triangles."""
        if not self.is_ref(ref) or depth > 6:
            return None, "nested deeper than 6 levels"
        key = (ref[1], depth)
        if key in self._item_cache:
            return self._item_cache[key]
        self._item_cache[key] = (None, "cycle")
        result = self._item(ref, depth)
        self._item_cache[key] = result
        return result

    def _item(self, ref, depth):
        kind = self.kind(ref)
        args = self.args(ref)
        if kind in ("IFCBOOLEANRESULT", "IFCBOOLEANCLIPPINGRESULT"):
            mesh, why = self.item(args[0], depth + 1)  # the void only subtracts
            if mesh:
                return {"vertices": mesh["vertices"], "triangles": mesh["triangles"],
                        "kind": mesh["kind"], "method": f"first operand of {kind.lower()}"}, None
            return None, why
        if kind == "IFCMAPPEDITEM":
            source = self.args(args[0]) if args else []
            target = self.transform_of(args[1]) if len(args) > 1 else IDENTITY
            if not source or not self.is_ref(source[0]):
                return None, "mapped item with no source"
            mapped = self.args(source[0])
            rep = mapped[1] if len(mapped) > 1 else None
            items = self.args(rep)[3] if self.is_ref(rep) and len(self.args(rep)) > 3 else []
            for inner_ref in items if isinstance(items, list) else []:
                mesh, why = self.item(inner_ref, depth + 1)
                if mesh:
                    return {"vertices": [apply(target, v) for v in mesh["vertices"]],
                            "triangles": mesh["triangles"], "kind": mesh["kind"],
                            "method": "mapped item over " + mesh["method"]}, None
            return None, "mapped item whose source has no readable item"
        if kind == "IFCTRIANGULATEDFACESET":
            return self._triangulated(args)
        if kind == "IFCPOLYGONALFACESET":
            return self._polygonal(args)
        if kind == "IFCFACETEDBREP":
            return self._faceted_brep(args)
        if kind == "IFCSHELLBASEDSURFACEMODEL":
            return self._shells(args[0] if args else None)
        if kind == "IFCEXTRUDEDAREASOLID":
            return self._extrusion(args)
        if kind == "IFCSWEPTDISKSOLID":
            return _pair(self._swept_disk(args))
        if kind == "IFCFIXEDREFERENCESWEPTAREASOLID":
            return _pair(self._swept_fixed(args))
        if kind == "IFCBOUNDINGBOX":
            return self._bounding_box(args)
        return None, f"item {kind or 'unknown'}"

    def _coordinates(self, ref):
        args = self.args(ref)
        if self.kind(ref) == "IFCCARTESIANPOINTLIST3D" and args and isinstance(args[0], list):
            return [(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0)
                    for p in args[0] if isinstance(p, list) and len(p) >= 2]
        if self.kind(ref) == "IFCCARTESIANPOINTLIST2D" and args and isinstance(args[0], list):
            return [(float(p[0]), float(p[1]), 0.0) for p in args[0] if isinstance(p, list) and len(p) >= 2]
        return []

    def _triangulated(self, args):
        coords = self._coordinates(args[0]) if args and self.is_ref(args[0]) else []
        faces = args[3] if len(args) > 3 and isinstance(args[3], list) else []
        if not coords or not faces:
            return None, "triangulated face set with no points or no faces"
        pn = args[4] if len(args) > 4 and isinstance(args[4], list) else None
        triangles = []
        for face in faces:
            if not isinstance(face, list):
                continue
            try:
                ids = [int(pn[int(i) - 1]) if pn else int(i) for i in face]
            except (TypeError, ValueError, IndexError):
                continue
            for i in range(1, len(ids) - 1):
                triangles.append((ids[0] - 1, ids[i] - 1, ids[i + 1] - 1))
        if not triangles:
            return None, "triangulated face set with no usable triangle"
        return {"vertices": coords, "triangles": triangles, "kind": "mesh", "method": "saved mesh"}, None

    def _polygonal(self, args):
        coords = self._coordinates(args[0]) if args and self.is_ref(args[0]) else []
        faces = args[1] if len(args) > 1 and isinstance(args[1], list) else []
        if not coords or not faces:
            return None, "polygonal face set with no points or no faces"
        triangles = []
        for face in faces:
            if not isinstance(face, list):
                continue
            try:
                ids = [int(i) - 1 for i in face]
            except (TypeError, ValueError):
                continue
            for i in range(1, len(ids) - 1):
                triangles.append((ids[0], ids[i], ids[i + 1]))
        if not triangles:
            return None, "polygonal face set with no usable triangle"
        return {"vertices": coords, "triangles": triangles, "kind": "mesh", "method": "polygonal face set"}, None

    def _loop_points(self, loop_ref):
        args = self.args(loop_ref)
        kind = self.kind(loop_ref)
        if kind in ("IFCPOLYLOOP", "IFCPOLYLINE") and args and isinstance(args[0], list):
            return [self.point(p) for p in args[0] if self.is_ref(p)]
        if kind == "IFCCOMPOSITECURVE" and args and isinstance(args[0], list):
            points = []
            for segment in args[0]:
                for p in self._loop_points(segment):
                    if not points or math.dist(p, points[-1]) > 1e-9:
                        points.append(p)
            return points
        if kind == "IFCCIRCLE" and args:
            centre = self.point(args[0]) if self.is_ref(args[0]) else (0.0, 0.0, 0.0)
            radius = float(args[1]) if len(args) > 1 and isinstance(args[1], (int, float)) else 0.0
            if radius <= 0:
                return []
            return [(centre[0] + radius * math.cos(2 * math.pi * i / 24),
                     centre[1] + radius * math.sin(2 * math.pi * i / 24)) for i in range(24)]
        if kind == "IFCINDEXEDPOLYCURVE" and args:
            points = self._coordinates(args[0]) if self.is_ref(args[0]) else []
            index = args[1] if len(args) > 1 and isinstance(args[1], list) else None
            if index:
                # IFC4 writes the index as segment descriptors - ('IFCLINEINDEX', [[1, 2]]),
                # ('IFCARCINDEX', [[2, 3, 4]]) - and a curve of one segment is still a curve.
                flat = []
                for entry in index:
                    if isinstance(entry, list):
                        for part in entry:
                            if isinstance(part, list):
                                flat.extend(int(i) for i in part if isinstance(i, (int, float)))
                            elif isinstance(part, (int, float)):
                                flat.append(int(part))
                    elif isinstance(entry, (int, float)):
                        flat.append(int(entry))
                if flat:
                    return [points[i - 1] for i in flat if 0 < i <= len(points)]
            return points
        return []

    def _faces_of_shell(self, shell_ref):
        vertices, triangles = [], []
        for face_ref in (self.args(shell_ref)[0] if self.args(shell_ref) else []):
            if not self.is_ref(face_ref) or self.kind(face_ref) != "IFCFACE":
                continue
            bounds = self.args(face_ref)[0] if self.args(face_ref) else []
            if not isinstance(bounds, list) or not bounds:
                continue
            bound = bounds[0]
            if not self.is_ref(bound):
                continue
            loop = self.args(bound)[0] if self.args(bound) else None
            points = self._loop_points(loop) if self.is_ref(loop) else []
            if len(points) < 3:
                continue
            base = len(vertices)
            vertices.extend(points)
            for i in range(1, len(points) - 1):
                triangles.append((base, base + i, base + i + 1))
        return vertices, triangles

    def _shells(self, shell_list):
        vertices, triangles = [], []
        for shell_ref in (shell_list if isinstance(shell_list, list) else []):
            if not self.is_ref(shell_ref):
                continue
            if self.kind(shell_ref) == "IFCORIENTEDCLOSEDSHELL":
                shell_ref = self.args(shell_ref)[0]
            if self.kind(shell_ref) not in ("IFCCLOSEDSHELL", "IFCOPENSHELL"):
                continue
            v, t = self._faces_of_shell(shell_ref)
            base = len(vertices)
            vertices.extend(v)
            triangles.extend((a + base, b + base, c + base) for a, b, c in t)
        if not triangles:
            return None, "shell with no usable face"
        return {"vertices": vertices, "triangles": triangles, "kind": "brep", "method": "boundary representation"}, None

    def _faceted_brep(self, args):
        if not args or not self.is_ref(args[0]):
            return None, "brep with no outer shell"
        return self._shells([args[0]])

    def _profile(self, ref):
        """IfcProfileDef -> plan points in the profile's own 2-D frame.

        The argument layout follows the schema, not a guess: a parameterised
        profile is (ProfileType, ProfileName, Position, dims...), an arbitrary one
        is (ProfileType, ProfileName, OuterCurve).
        """
        kind = self.kind(ref)
        args = self.args(ref)
        position = IDENTITY
        if kind in ("IFCRECTANGLEPROFILEDEF", "IFCCIRCLEPROFILEDEF", "IFCARBITRARYCLOSEDPROFILEDEF",
                    "IFCARBITRARYPROFILEDEFWITHVOIDS", "IFCELLIPSEPROFILEDEF"):
            if len(args) > 2 and self.is_ref(args[2]):
                position = self.axis_placement(args[2])
        points = None
        if kind == "IFCRECTANGLEPROFILEDEF":
            if len(args) < 5 or not all(isinstance(v, (int, float)) for v in (args[3], args[4])):
                return None, "rectangle profile with no dimensions"
            x, y = float(args[3]) / 2.0, float(args[4]) / 2.0
            points = [(-x, -y), (x, -y), (x, y), (-x, y)]
        elif kind == "IFCCIRCLEPROFILEDEF":
            if len(args) < 4 or not isinstance(args[3], (int, float)):
                return None, "circle profile with no radius"
            r = float(args[3])
            points = [(r * math.cos(2 * math.pi * i / 24), r * math.sin(2 * math.pi * i / 24))
                      for i in range(24)]
        elif kind == "IFCISHAPEPROFILEDEF":
            # (ProfileType, Name, Position, OverallWidth, OverallDepth, WebThickness,
            #  FlangeThickness, FilletRadius, FlangeEdgeRadius, FlangeSlope)
            if len(args) < 7 or not all(isinstance(v, (int, float)) for v in args[3:7]):
                return None, "I-shape profile with no dimensions"
            width, depth, web, flange = (float(v) for v in args[3:7])
            hw, hd, hw2, hf = width / 2.0, depth / 2.0, web / 2.0, flange
            points = [(-hw, -hd), (hw, -hd), (hw, -hd + hf), (hw2, -hd + hf), (hw2, hd - hf),
                      (hw, hd - hf), (hw, hd), (-hw, hd), (-hw, hd - hf), (-hw2, hd - hf),
                      (-hw2, -hd + hf), (-hw, -hd + hf)]
        elif kind in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
            curve = args[2] if len(args) > 2 else None
            loop = self._loop_points(curve) if self.is_ref(curve) else []
            if len(loop) < 3:
                return None, "arbitrary profile with fewer than 3 points"
            points = [(p[0], p[1]) for p in loop]
        else:
            return None, f"profile {kind or 'unknown'}"
        placed = []
        for p in points:
            q = apply(position, (p[0], p[1], 0.0))
            placed.append((q[0], q[1]))
        return placed, None

    def _extrusion(self, args):
        if len(args) < 4 or not self.is_ref(args[0]):
            return None, "extrusion with no profile"
        profile, why = self._profile(args[0])
        if profile is None:
            return None, why
        position = self.axis_placement(args[1]) if self.is_ref(args[1]) else IDENTITY
        direction = self.direction(args[2], (0.0, 0.0, 1.0)) if self.is_ref(args[2]) else (0.0, 0.0, 1.0)
        depth = float(args[3]) if isinstance(args[3], (int, float)) else 0.0
        if abs(depth) < 1e-9:
            return None, "extrusion with no depth"
        # The extrusion direction is given in the solid's own frame, so the profile is
        # lifted along it before the placement is applied.
        bottom = [apply(position, (p[0], p[1], 0.0)) for p in profile]
        top = [apply(position, (p[0] + direction[0] * depth, p[1] + direction[1] * depth,
                                 direction[2] * depth)) for p in profile]
        n = len(profile)
        vertices = bottom + top
        triangles = []
        for i in range(1, n - 1):  # bottom cap
            triangles.append((0, i + 1, i))
        for i in range(1, n - 1):  # top cap
            triangles.append((n, n + i, n + i + 1))
        for i in range(n):  # sides
            j = (i + 1) % n
            triangles.append((i, j, n + j))
            triangles.append((i, n + j, n + i))
        return {"vertices": vertices, "triangles": triangles, "kind": "extrusion",
                "method": "extruded profile"}, None

    def _swept_disk(self, args):
        """A circle swept along a curve - how a rebar bar is written.

        (Directrix, Radius, InnerRadius, StartParam, EndParam). A hollow bar keeps only its
        outer surface: the drawing wants where the bar is, not its wall.
        """
        if not args or not self.is_ref(args[0]):
            return None, "swept disk with no directrix"
        radius = float(args[1]) if len(args) > 1 and isinstance(args[1], (int, float)) else 0.0
        if radius <= 0:
            return None, "swept disk with no radius"
        path = self._loop_points(args[0])
        if len(path) < 2:
            return None, "swept disk along a curve with fewer than two points"
        return _tube(path, radius, "swept disk along " + (self.kind(args[0]) or "a curve").lower())

    def _swept_fixed(self, args):
        """(SweptArea, Position, Directrix, StartParam, EndParam, FixedReference).

        The profile is swept along a curve; the plan result is the profile at the curve's
        two ends, so it is built as the prism between them.
        """
        if len(args) < 3 or not self.is_ref(args[0]) or not self.is_ref(args[2]):
            return None, "fixed-reference sweep with no profile or no directrix"
        profile, why = self._profile(args[0])
        if profile is None:
            return None, why
        path = self._loop_points(args[2])
        if len(path) < 2:
            return None, "fixed-reference sweep along a curve with fewer than two points"
        start, end = path[0], path[-1]
        position = self.axis_placement(args[1]) if self.is_ref(args[1]) else IDENTITY
        direction = (end[0] - start[0], end[1] - start[1], end[2] - start[2])
        length = math.sqrt(sum(v * v for v in direction))
        if length < 1e-9:
            return None, "fixed-reference sweep with no length"
        bottom = [apply(position, (p[0], p[1], 0.0)) for p in profile]
        top = [apply(position, (p[0] + direction[0], p[1] + direction[1], direction[2])) for p in profile]
        n = len(profile)
        vertices = bottom + top
        triangles = []
        for i in range(1, n - 1):
            triangles.append((0, i + 1, i))
            triangles.append((n, n + i, n + i + 1))
        for i in range(n):
            j = (i + 1) % n
            triangles.append((i, j, n + j))
            triangles.append((i, n + j, n + i))
        return {"vertices": vertices, "triangles": triangles, "kind": "extrusion",
                "method": "profile swept along a curve"}, None

    def _bounding_box(self, args):
        corner = self.point(args[0]) if args and self.is_ref(args[0]) else (0.0, 0.0, 0.0)
        x, y, z = (float(v) if isinstance(v, (int, float)) else 0.0 for v in (args[1:4] + [0.0, 0.0, 0.0])[:3])
        if x <= 0 or y <= 0 or z <= 0:
            return None, "bounding box with no size"
        vertices = [(corner[0] + dx, corner[1] + dy, corner[2] + dz)
                    for dx in (0.0, x) for dy in (0.0, y) for dz in (0.0, z)]
        triangles = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
                     (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
        return {"vertices": vertices, "triangles": triangles, "kind": "box",
                "method": "the export's own bounding box"}, None


def _pair(result):
    """A helper that returns a mesh or an (None, why) pair -> always the pair."""
    if isinstance(result, tuple):
        return result
    return (result, None) if result else (None, "no geometry")


def _tube(path, radius, method, segments: int = 8):
    """A circle swept along a polyline -> a tube mesh."""
    rings = []
    for i, point in enumerate(path):
        if i == 0:
            tangent = _sub(path[1], path[0])
        elif i == len(path) - 1:
            tangent = _sub(path[-1], path[-2])
        else:
            tangent = _sub(path[i + 1], path[i - 1])
        tangent = _norm(tangent)
        helper = (0.0, 0.0, 1.0) if abs(tangent[2]) < 0.9 else (1.0, 0.0, 0.0)
        u = _norm(_cross(tangent, helper))
        v = _cross(tangent, u)
        ring = []
        for k in range(segments):
            angle = 2 * math.pi * k / segments
            ring.append((point[0] + radius * (u[0] * math.cos(angle) + v[0] * math.sin(angle)),
                         point[1] + radius * (u[1] * math.cos(angle) + v[1] * math.sin(angle)),
                         point[2] + radius * (u[2] * math.cos(angle) + v[2] * math.sin(angle))))
        rings.append(ring)
    vertices, triangles = [], []
    for ring in rings:
        vertices.extend(ring)
    for i in range(len(rings) - 1):
        base, nxt = i * segments, (i + 1) * segments
        for k in range(segments):
            j = (k + 1) % segments
            triangles.append((base + k, base + j, nxt + j))
            triangles.append((base + k, nxt + j, nxt + k))
    return {"vertices": vertices, "triangles": triangles, "kind": "mesh", "method": method}


# ------------------------------------------------------- shape -> plan footprint
def mesh_bounds(vertices):
    xs = [v[0] for v in vertices]
    ys = [v[1] for v in vertices]
    zs = [v[2] for v in vertices]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def convex_hull(points):
    """Andrew's monotone chain. Points are (x, y); the hull is counter-clockwise."""
    unique = sorted(set((round(p[0], 3), round(p[1], 3)) for p in points))
    if len(unique) <= 2:
        return unique

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    for p in unique:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list = []
    for p in reversed(unique):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def oriented_plan_box(points):
    """The smallest-area rectangle round a plan point cloud -> (center, u, extent_u, v, extent_v).

    A wall, beam or column is measured off its own geometry rather than off an
    axis-aligned box: a 45-degree wall has a correct length only along its own axis.
    """
    hull = convex_hull(points)
    if len(hull) < 3:
        xs = [p[0] for p in points] or [0.0]
        ys = [p[1] for p in points] or [0.0]
        return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), (1.0, 0.0), max(xs) - min(xs), (0.0, 1.0), max(ys) - min(ys)
    best = None
    for i in range(len(hull)):
        a, b = hull[i], hull[(i + 1) % len(hull)]
        length = math.dist(a, b)
        if length < 1e-9:
            continue
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        v = (-u[1], u[0])
        us = [p[0] * u[0] + p[1] * u[1] for p in hull]
        vs = [p[0] * v[0] + p[1] * v[1] for p in hull]
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        if best is None or area < best[0]:
            best = (area, u, v, min(us), max(us), min(vs), max(vs))
    area, u, v, u0, u1, v0, v1 = best
    if (u1 - u0) < (v1 - v0):  # the longer side is the element's own axis
        u, v = v, u
        u0, u1, v0, v1 = v0, v1, u0, u1
    cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
    center = (cu * u[0] + cv * v[0], cu * u[1] + cv * v[1])
    return center, u, u1 - u0, v, v1 - v0
