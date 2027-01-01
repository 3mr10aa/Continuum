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

from ...units import INSUNITS_TO_MM, mm_per_unit
#: There is no byte ceiling here. There was one - 200 MB - and it was the third answer to a
#: question the reader had already answered twice (12 MB for a DXF, 6 MB for a DWG). A 14 MB DXF
#: was refused at the reader's door and would have been parsed here, so the largest guard guarded
#: nothing. The ceiling now has one owner, `continuum_mcp/reader/limits.py`, and the reader passes
#: it in as `max_bytes`; a caller that wants a ceiling passes its own.
MAX_BYTES = None
#: A memory guard, not a limit on what a drawing may contain: this machine holds about a
#: million primitives, so a drawing that expands past the guard is refused by name instead of
#: taking the process down with it. Raise it with READER_MAX_ENTITIES on a machine with more
#: memory. A cap in the code refused a real city map, and a refusal is not a reading.
# The parser's caps are declared once, in continuum_mcp/reader/limits.py, with every other
# ceiling this build applies and with the counter each one fires. They stay module attributes
# here so a test can raise one without touching the file.
from ...reader.limits import (MAX_ENTITIES, MAX_DEPTH, HATCH_LINES_PER_HATCH,  # noqa: E402
                              HATCH_LINE_BUDGET as _declared_hatch_budget)
from ...reader import limits as _reader_limits  # noqa: E402
#: How many hatch lines one drawing may carry, or None for every line the patterns ask for.
#:
#: There is no cap by default. There was one - 5,000 - and it was silent: on 26-3 it stopped
#: after 5,001 lines and 23 fills kept no lines at all, while `hatches_capped` read 0 because
#: that counter only watched the per-hatch limit. The drawing has 13,078 lines and the reader
#: reported 5,001 as if it were the whole of them.
#:
#: A cap is still allowed for a pathological file, and it is set by name, never guessed: set
#: READER_HATCH_LINE_BUDGET to a number and any truncation it causes is raised as a finding with
#: the number of lines and fills it took away.
HATCH_LINE_BUDGET = _declared_hatch_budget
#: And how many one hatch may carry: a boundary a few millimetres across with a pattern scaled
#: to it would otherwise ask for tens of thousands on its own.
# (HATCH_LINES_PER_HATCH is imported above, from the same file as the rest of the ceilings.)
#: A DXF record type: the value that follows group code 0 (LINE, LWPOLYLINE, INSERT ...).
_RECORD_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)  # x' = a*x + c*y + e ; y' = b*x + d*y + f


#: The reader boundary's exit codes (contract 1.10): a failure is a number, not an exception
#: inside the application. 0 read, 2 refused or unreadable, 3 read but partial, 4 not installed,
#: 5 the reader failed, 6 it timed out.
EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6


#: Records that structure a DXF rather than draw in it. A BLOCK or an ENDBLK is not an entity
#: the reader failed to read, and counting one as unsupported puts a defect in the ledger for
#: every drawing that defines a block.
NOT_AN_ENTITY = {"BLOCK", "ENDBLK", "SEQEND", "SECTION", "ENDSEC", "EOF", "TABLE", "ENDTAB",
                 "CLASS", "BLOCK_RECORD"}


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


def _lines(text):
    """The file's lines, one at a time, out of the string that is already held.

    `io.StringIO(text)` copies the whole file into a second buffer - on an 80 MB DXF that is
    another 80 MB alive for the length of the parse, for no gain: the text is already in memory
    and a line is a slice of it. This walks the string by index and yields the slices, so the
    only copy of the file is the one that was decoded.
    """
    if isinstance(text, str) and os.environ.get("CONTINUUM_RECORD_STREAM") == "stringio":
        # The old path, kept so the two can be measured against each other on the same file in
        # the same minute: a comparison across two runs on a busy machine is not a comparison.
        stream = io.StringIO(text)
        while True:
            line = stream.readline()
            if not line:
                return
            yield line
        return
    if isinstance(text, str):
        start = 0
        length = len(text)
        while start < length:
            end = text.find("\n", start)
            if end < 0:
                yield text[start:]
                return
            yield text[start:end + 1]
            start = end + 1
        return
    for line in text:
        yield line



class _BlockRecords:
    """A block definition's records, read out of the text when they are asked for.

    A definition is a stencil: a file can carry a thousand and place ten, and the ten that are
    placed are the only ones whose records anything needs. Building a `_Record` for every group
    pair of every definition held 47.5 MB of them on an 11.7 MB DXF (measured: peak 207.8 MB
    with them, 160.3 MB without), for records the reading then threw away. Two integers and the
    text are kept instead; the records are made when an INSERT places the block, then dropped.
    """

    __slots__ = ("text", "start", "end", "count")

    def __init__(self, text, start, end, count):
        self.text, self.start, self.end, self.count = text, start, end, count

    def __len__(self):
        return self.count

    def __bool__(self):
        return self.count > 0

    def __iter__(self):
        return _group_stream(_records(self.text[self.start:self.end]))


class _LazyRecord:
    """One record inside a block definition, fetched by position when it is asked for.

    A hatch inside a block names its boundary with handles that point at records living in the
    block. Holding those records kept every block interior in memory for the sake of the few a
    fill points at; the position costs two values instead.
    """

    __slots__ = ("blocks", "name", "ordinal", "_cache")

    def __init__(self, blocks, name, ordinal):
        self.blocks, self.name, self.ordinal, self._cache = blocks, name, ordinal, None

    def _record(self):
        if self._cache is None:
            entry = self.blocks.get(self.name)
            if entry is None:
                return None
            view = self.blocks[self.name][1]
            records = list(_records(view.text[view.start:view.end]))
            # The span begins at the BLOCK record itself, so the first entity of the definition
            # is at ordinal + 1. Reading at the ordinal gave every fill the record before its
            # boundary, and one hatch on a sheet went missing.
            index = self.ordinal + 1
            self._cache = records[index] if index < len(records) else None
        return self._cache

    @property
    def kind(self):
        record = self._record()
        return "" if record is None else record.kind

    @property
    def data(self):
        record = self._record()
        return () if record is None else record.data

    @property
    def children(self):
        record = self._record()
        return () if record is None else record.children

    def first(self, code, default=None):
        record = self._record()
        return default if record is None else record.first(code, default)

    def num(self, code, default=0.0):
        record = self._record()
        return default if record is None else record.num(code, default)


def _block_slices(text):
    """Each BLOCK definition's name, base point and the span of text it occupies.

    One scan of the same group stream, keeping integers instead of records, and walking the
    string by index so no line objects are made either. The names follow the same three rules
    the record pass used: group 2, then group 3 for an anonymous block, then the BLOCK_RECORD
    table by owner handle.
    """
    found = []
    section = None
    current = None
    length = len(text)
    position = 0

    def next_pair(at):
        if at >= length:
            return None
        first_end = text.find("\n", at)
        if first_end < 0:
            return None
        second_start = first_end + 1
        if second_start >= length:
            return None
        second_end = text.find("\n", second_start)
        if second_end < 0:
            second_end = length
        return (text[at:first_end], text[second_start:second_end], at,
                min(second_end + 1, length))

    while True:
        item = next_pair(position)
        if item is None:
            break
        code_line, value_line, pair_start, position = item
        try:
            code = int(code_line.strip())
        except ValueError:
            continue
        value = value_line.rstrip("\r\n")
        if code == 0:
            kind = value.strip()
            if kind == "SECTION":
                item = next_pair(position)
                if item is None:
                    break
                section = item[1].strip()
                position = item[3]
                continue
            if kind == "ENDSEC":
                if section == "BLOCKS" and current is not None:
                    current["end"] = pair_start
                    found.append(current)
                    current = None
                section = None
                continue
            if section != "BLOCKS":
                continue
            if kind == "BLOCK":
                if current is not None:
                    current["end"] = pair_start
                    found.append(current)
                current = {"name": "", "base": (0.0, 0.0), "start": pair_start,
                           "end": None, "kinds": {}, "owner": "", "from_group3": False,
                           "header": True}
                continue
            if kind == "ENDBLK":
                if current is not None:
                    current["end"] = pair_start
                    found.append(current)
                    current = None
                continue
            if current is not None:
                current["kinds"][kind] = current["kinds"].get(kind, 0) + 1
                # The block's own header ends at its first entity: group 10 after that is a
                # point inside the block, not the block's base point. Reading it as the base
                # moved 26-3's blocks by the first line's coordinates and lost 16 walls.
                current["header"] = False
            continue
        if current is None or section != "BLOCKS" or not current["header"]:
            continue
        if code == 2 and not current["name"]:
            current["name"] = value.strip()
        elif code == 3 and not current["name"]:
            current["name"] = value.strip()
            current["from_group3"] = bool(value.strip())
        elif code == 330:
            current["owner"] = value.strip().upper()
        elif code == 10:
            try:
                current["base"] = (float(value.strip()), current["base"][1])
            except ValueError:
                pass
        elif code == 20:
            try:
                current["base"] = (current["base"][0], float(value.strip()))
            except ValueError:
                pass
    if current is not None:
        current["end"] = length
        found.append(current)
    return found


def _referenced_handles(text):
    """Every handle a HATCH points at, which is the only reason a record is kept by handle.

    The boundary of a fill is stated as handles of the entities that enclose it, so those
    records have to be reachable while the hatch is read. Every other record was kept too, and
    on a 62.9 MB DXF that was 236 MB of records nothing ever asked for (measured: peak 1,114 MB
    with them, 878 MB without).
    """
    wanted = set()
    for record in _records(text):
        if record.kind != "HATCH":
            continue
        for code, value in record.data:
            if code == 330:
                handle = (value or "").strip().upper()
                if handle:
                    wanted.add(handle)
    return wanted

def _records(text: str):
    """Group-code pairs, read as a stream.

    `text.splitlines()` is a list of every line in the file: on an 80 MB DXF that is 9.7
    million line objects, about half a gigabyte before a single record is built, and it is
    what put a 14 MB DWG over a 2 GB machine's head. The lines are read one at a time here
    instead - the same records, without the copy of the file that was only ever a means to
    them.
    """
    stream = _lines(text)
    number = 0
    current = None
    pending = None
    pending_value = None
    while True:
        # The one number that cannot be wrong: what this process is holding, checked while the
        # parse runs. `_WALK["name"]` is set by `read_dxf`; a caller that reads records directly
        # (a test, a helper) leaves it None and pays nothing.
        _WALK["records"] += 1
        if _WALK["name"] and _WALK["records"] % _reader_limits.WATCH_EVERY_RECORDS == 0:
            _refusal = _reader_limits.live_watch(_WALK["name"], _WALK["records"])
            if _refusal is not None:
                raise OutOfMemory(_refusal["message"], _refusal["needed_mb"],
                                  _refusal["available_mb"], _refusal["at_record"])
        code_line = pending if pending is not None else next(stream, "")
        pending = None
        if not code_line:
            break
        value_line = pending_value if pending_value is not None else next(stream, "")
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
                following = next(stream, "")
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
                probe = next(stream, "")
                if not probe:
                    break
                if probe.strip() != "0":
                    fragment.append(probe.strip()[:80])
                    continue
                # A record starts with group code 0 and an alphabetic type: that pair is the
                # only place the stream can be picked up again without guessing.
                following = next(stream, "")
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
        # A filled quadrilateral, and its corners are NOT in outline order in the record: DXF
        # writes 10, 11, 13, 12, so the outline runs 10 -> 11 -> 13 -> 12. Read in record order
        # the four corners are a bowtie - two triangles meeting at a point - whose area is zero,
        # so every SOLID came out as a shape with no area. The fourth corner repeats the third
        # when the record is a triangle.
        p0, p1 = (r.num(10), r.num(20)), (r.num(11), r.num(21))
        p2, p3 = (r.num(12), r.num(22)), (r.num(13), r.num(23))
        points = [p0, p1, p3, p2]
        if p3 == p2:
            points = [p0, p1, p3]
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
        # The annotations, kept in their own list: a dimension, a hatch and a leader are records
        # about the drawing, not primitives of it, and putting them in `out` gave them no `pts`
        # and broke every consumer that expects geometry there.
        self.annotations = []
        self.unsupported = {}
        # A count of unread records by type says a drawing has 87 problems; naming the records
        # says which 87. Every unread record is kept here with its handle.
        self.unsupported_records = []
        self.ignored = {}
        self.read_by_kind = {}
        # Named, so a drawing past the entity guard is a report rather than a refusal.
        self.guard = {"limit": MAX_ENTITIES, "over": False, "entities_at_the_guard": None}
        self.hatch_counts = {"boundaries": 0, "lines_generated": 0, "capped": 0,
                             "fills_left_without_lines": 0, "line_budget": HATCH_LINE_BUDGET,
                             # A HATCH that states no boundary is a fill with nothing to be the
                             # fill of. Counted, because one of them is a fact and a hundred of
                             # them are a number; silence is the only unacceptable answer.
                             "records_without_boundary": 0}
        # One entry per HATCH record: its handle, the boundary it states, and the handles of the
        # lines it generated. The lines carry `{handle}/h0..n` and the boundaries `{handle}/b0..n`,
        # so the identity is in the primitives already. The boundary is recorded here even when it
        # is not emitted as a primitive - a record that generated lines returns before emitting
        # its boundary, and 26 regions on 26-3 were invisible for it - and recording it here is
        # not the same as drawing it: the drawn primitives are what the coverage count divides.
        self.hatch_regions = []
        self._extents = {}
        self.max_depth = 0          # how deep block references were expanded
        self.depth_capped = 0       # inserts left unexpanded because they sat at the depth cap
        self.depth_capped_handles = []
        self.expanded = 0           # block references expanded
        self.block_names = set()    # the blocks that were expanded
        self.layer_changes = 0      # records whose layer came from the insert, not from them
        self.attribs = 0            # attribute values drawn as the text they are
        self.attdefs_not_drawn = 0  # field templates seen and deliberately not drawn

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
        # The entity guard used to refuse the drawing. It protects memory, not the format: what a
        # drawing may contain is not this number's business, and a refusal is not a reading. Past
        # the guard the read continues and says so, so the payload carries "this drawing is bigger
        # than the guard" instead of the file being turned away with nothing. What actually stops
        # a read now is memory, and that failure names the file and the phase it happened in.
        if MAX_ENTITIES and len(self.out) >= MAX_ENTITIES:
            self.guard["over"] = True
            self.guard["entities_at_the_guard"] = MAX_ENTITIES
        self.out.append(entity)

    def walk(self, records, transform=IDENTITY, parent="", layer="", depth=0, filled_tags=frozenset()):
        for r in records:
            if r.kind == "ATTDEF":
                # An ATTDEF is the template of a field, not the field: its default value is what
                # the program offers, not what the drawing states. Drawn as text it put a default
                # on the sheet beside the value that had actually been filled in - and on 26-3 it
                # was one of the three copies that made 80 elevation marks out of 40.
                tag = (r.first(2, "") or "").strip()
                if tag and tag in filled_tags:
                    self.attdefs_not_drawn += 1
                    continue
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
                    # A hatch on a sheet is counted by `hatch()` and was never written into the
                    # ledger: 26-3 read 262 hatches and listed 251, and the eleven on paper were
                    # the difference. A count that disagrees with the list it describes is the
                    # defect this ledger exists to prevent.
                    self._record_hatch(r, layer)
                elif r.kind == "INSERT":
                    self.read_by_kind["INSERT"] = self.read_by_kind.get("INSERT", 0) + 1
                    self.insert(r, transform, parent, layer, depth)
                else:
                    e = self._block_layer(_primitive(r), layer)
                    if e is not None:
                        if r.kind == "LEADER":
                            # A leader points at something; it is not the something.
                            e["annotation"] = "leader_graphics"
                            self.annotations.append({"type": "leader", "layer": _layer_of(r, layer),
                                                     "handle": r.first(5, "").strip()})
                        self.read_by_kind[r.kind] = self.read_by_kind.get(r.kind, 0) + 1
                        self.emit(e)
                for prim in self.out[before:]:
                    prim["space"] = "paper"
                if len(self.out) > before or r.kind in ("HATCH", "INSERT"):
                    continue
                if r.kind in NOT_AN_ENTITY:
                    # A BLOCK, an ENDBLK and the rest of the structure are not entities the
                    # reader failed to read: they are the file's own punctuation. Counting them
                    # as unsupported made every drawing with a block definition report a record
                    # it could not read - a defect named where there was none.
                    continue
                self.unsupported[r.kind] = self.unsupported.get(r.kind, 0) + 1
                self.unsupported_records.append({"kind": r.kind, "handle": r.first(5, "").strip()})
                continue
            if r.kind == "HATCH":
                _before_hatch = len(self.out)
                self.hatch(r, transform, parent, layer)
                for _prim in self.out[_before_hatch:]:
                    # The pattern's lines are drawn graphics; the fill's boundary is the fill.
                    # Marking both left the boundary out of the drawing's entities, and a solid
                    # fill has no lines at all - so 280 fills on 26-3 arrived as 280 regions and
                    # no geometry, and the six hatches on sheet D01 read as zero.
                    if _prim.get("type") == "hatch_line":
                        _prim["annotation"] = "hatch_graphics"
                # One record per HATCH, whatever its boundary draws: the count a reader compares
                # is hatches, not the lines of one.
                self._record_hatch(r, layer)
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
                    # Everything this dimension draws - its extension lines, its dimension line,
                    # its arrows, its text - is annotation, not building geometry. Tagged where
                    # it is emitted, so the projection can keep it out of `entities` without
                    # guessing from the layer name: a drawing that puts a dimension on WALLS is
                    # still a dimension.
                    _before_dimension = len(self.out)
                    handle = r.first(5, "").strip() or f"d{len(self.out)}"
                    if parent:
                        handle = f"{parent}/{handle}"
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
                        "measure": self._rounded(r.num(42, 0.0)),
                        "dim_line": list(_apply(transform, (r.num(10), r.num(20)))),
                        "dim_type": int(r.num(70, 0)) & 7,
                        "text": _clean_text(r.first(1, "") or ""),
                        "block": name,
                    })
                    # One dimension, however many lines and one text its block draws: the count
                    # a reader compares is dimensions, not the pieces of one.
                    for _prim in self.out[_before_dimension:]:
                        _prim["annotation"] = "dimension_graphics"
                    self.out[-1]["annotation"] = "dimension"
                    self.read_by_kind["DIMENSION"] = self.read_by_kind.get("DIMENSION", 0) + 1
                    continue
                self.unsupported["DIMENSION"] = self.unsupported.get("DIMENSION", 0) + 1
                self.unsupported_records.append({"kind": "DIMENSION",
                                                 "handle": r.first(5, "").strip()})
                continue
            e = self._block_layer(_primitive(r), layer)
            if e is None:
                if r.kind in NOT_AN_ENTITY:
                    # The BLOCKS section's own punctuation, walked as part of a definition: a
                    # BLOCK record draws nothing and is not a record the reader failed to read.
                    continue
                self.unsupported[r.kind] = self.unsupported.get(r.kind, 0) + 1
                self.unsupported_records.append({"kind": r.kind, "handle": r.first(5, "").strip()})
                continue
            self.read_by_kind[r.kind] = self.read_by_kind.get(r.kind, 0) + 1
            if r.kind == "LEADER":
                # A leader points at something; it is not the something. It stays in the record
                # as annotation graphics and out of `entities`, which is where building geometry
                # is counted.
                e["annotation"] = "leader_graphics"
                self.annotations.append({"type": "leader", "layer": _layer_of(r, layer),
                                         "handle": r.first(5, "").strip(),
                                         "pts": list((_primitive(r) or {}).get("pts") or [])})
            if parent:
                # The points are this entity's own copy - the block expansion builds them - so
                # they are moved where they are. Building a second list per entity put a whole
                # drawing's worth of coordinates in memory a second time, and on the block-heavy
                # city maps that was where the read ran out.
                points = e["pts"]
                for index, point in enumerate(points):
                    points[index] = _apply(transform, point)
                if "center" in e:
                    e["center"] = _apply(transform, e["center"])
                    e["r"] *= math.hypot(transform[0], transform[1])
                if e["layer"] == "0":
                    e["layer"] = layer
                e["handle"] = f"{parent}/{e['handle'] or len(self.out)}"
                e["parent"] = parent
            elif not e["handle"]:
                # A file with no handles still needs a name per primitive, and the name has to
                # name one thing: deriving it from the geometry alone gave two entities drawn
                # on top of each other the same name, so a refused pair of them read as one
                # face meeting itself. The position in the file is what tells them apart.
                e["handle"] = ("g" + hashlib.sha1(repr((e["type"], e["pts"])).encode()).hexdigest()[:10]
                               + f".{len(self.out)}")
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
                    seen_first = True
                    pending = "skip"
                    continue
                pending = float(value)
            elif code == 20 and pending not in (None, "skip"):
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

    # A measured number is rounded once, where it leaves the file, and the record says so.
    # Group 42 of a dimension on 26-3 comes out 8399.999999999629 for a wall drawn 8400 mm
    # apart: a reader that prints that has printed a number nobody can use, and a reader that
    # rounds it silently has hidden a decision. 1e-6 mm is finer than any drawing, and the
    # rounding is named in `annotation_rounding` beside the numbers it was applied to.
    ANNOTATION_DECIMALS_MM = 6

    def _rounded(self, value):
        try:
            return round(float(value), self.ANNOTATION_DECIMALS_MM)
        except (TypeError, ValueError):
            return value

    def _record_hatch(self, r, layer):
        """One ledger record per HATCH, wherever it is drawn.

        A hatch on a sheet and a hatch in model space are the same reading, so they are written
        by the same code: the paper path counted them and never listed them, and the ledger then
        said 262 where the list held 251.
        """
        _boundary = _primitive(r) or {}
        self.annotations.append({"type": "hatch", "layer": _layer_of(r, layer),
                                 "handle": r.first(5, "").strip(),
                                 # What the hatch covers, so an annotation carries a number and
                                 # not only a shape: a fill with no area is a fill over nothing.
                                 "area": self._rounded(_polygon_area(_boundary.get("pts") or []))})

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
        base = {"layer": _layer_of(r, layer), "closed": True,
                "handle": r.first(5, "") or "", "parent": parent,
                "pattern": info["name"], "solid": info["solid"],
                "pattern_scale": info["scale"], "pattern_angle": info["angle_deg"]}
        self.read_by_kind["HATCH"] = self.read_by_kind.get("HATCH", 0) + 1
        self.hatch_counts["boundaries"] += len(loops)
        region = {"handle": base["handle"], "layer": base["layer"], "pattern": info["name"],
                  "solid": info["solid"], "loops": loops,
                  # Where the fill is drawn. The record knows its own space and sheet, and the
                  # primitives it emits are looked up after a filter that drops some of them, so
                  # the place is kept here where it cannot be lost: 36 of 26-3's 242 fills are the
                  # same loop drawn on more than one sheet.
                  "layout": (r.first(410, "") or "").strip(),
                  "space": "paper" if (r.first(67, "0") or "").strip() == "1" else "model",
                  "line_handles": [], "boundary_handles": []}
        self.hatch_regions.append(region)
        if not loops:
            self.hatch_counts["records_without_boundary"] += 1
        budget = HATCH_LINE_BUDGET
        spent = self.hatch_counts["lines_generated"]
        if not info["solid"] and loops and (budget is None or spent < budget):
            if HATCH_LINES_PER_HATCH is None:
                # No ceiling on one fill: the pattern asks for what it asks for, and the drawing's
                # own budget (HATCH_LINE_BUDGET, also None by default) is the only ceiling there is.
                room = None if budget is None else budget - spent
            else:
                room = HATCH_LINES_PER_HATCH if budget is None else min(HATCH_LINES_PER_HATCH, budget - spent)
            handles = []
            for index, segment in enumerate(hatch_module.generate_iter(
                    loops, info["pattern_lines"], info["scale"], info["angle_deg"],
                    info["double"], limit=room)):
                self.emit({**base, "type": "hatch_line", "closed": False,
                           "pts": [tuple(segment[0]), tuple(segment[1])],
                           "handle": f"{base['handle']}/h{index}"})
                handles.append(f"{base['handle']}/h{index}")
            lines = handles
            region["line_handles"] = handles
            self.hatch_counts["lines_generated"] += len(handles)
            if HATCH_LINES_PER_HATCH is not None and len(handles) >= HATCH_LINES_PER_HATCH:
                # A cap that fires says so: which fill, and how many of its lines were not drawn.
                self.hatch_counts["capped"] += 1
                self.hatch_counts.setdefault("capped_fills", []).append(
                    {"handle": base["handle"], "layer": base["layer"],
                     "lines_drawn": len(lines), "limit": HATCH_LINES_PER_HATCH})
                region["lines_capped_at"] = HATCH_LINES_PER_HATCH
        elif not info["solid"] and loops:
            # The budget ran out: this fill's lines were never generated, and before this line
            # the drawing said nothing about them - 5,001 lines in and 8,077 missing, with
            # `hatches_capped: 0` reported as if nothing had been held back. A cap that is not
            # counted is an absent value written as a measured one.
            self.hatch_counts["fills_left_without_lines"] += 1
            region["lines_not_generated"] = "the line budget was already spent when this fill was read"
        # The boundary is drawn geometry and the fill is what it fills: two claims about the same
        # loop, and neither repeats the other. Returning here once the pattern's lines were
        # generated left the boundary out - with the line budget unset every patterned fill draws
        # its lines, so five boundaries on 26-3's concrete layers stopped being primitives and
        # sheet A01 read one item short of its own drawing.
        for index, loop in enumerate(loops):
            self.emit({**base, "type": "poly", "pts": loop, "fill": bool(info["solid"]),
                       "handle": f"{base['handle']}/b{index}"})
            region["boundary_handles"].append(f"{base['handle']}/b{index}")

    def insert(self, r, transform, parent, layer, depth):
        if depth >= MAX_DEPTH:
            # A block nested deeper than the cap is left unexpanded. The cap is allowed; going
            # past it in silence is not, so the insert is counted by name and its handle kept.
            self.depth_capped += 1
            if len(self.depth_capped_handles) < 20:
                self.depth_capped_handles.append(r.first(5, "") or "")
            return
        # A block stands for something - a room, a door, a window type - and what it stands for
        # is in the ATTRIB children the grouping attached to this INSERT. Reading them is the
        # difference between "18 rooms" and "18 rooms called what".
        attributes = {}
        attrib_children = []
        for child in getattr(r, "children", None) or ():
            if child.kind == "ATTRIB":
                tag = (child.first(2, "") or "").strip()
                value = _clean_text(child.first(1, "") or "")
                if tag:
                    attributes[tag] = value
                self.read_by_kind["ATTRIB"] = self.read_by_kind.get("ATTRIB", 0) + 1
                attrib_children.append((tag, value, child))
        name = r.first(2, "").strip()
        self.expanded += 1
        self.block_names.add(name)
        self.max_depth = max(self.max_depth, depth + 1)
        base, records = self.blocks.get(name, ((0.0, 0.0), []))
        own_layer = r.first(8, "0").strip()
        if own_layer == "0" and layer:
            own_layer = layer
            self.layer_changes += 1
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
                           "closed": False, "parent": parent, "attributes": dict(attributes),
                           "pts": [_apply(m, base)], "center": center,
                           "width": (extent[2] - extent[0]) * scale_x, "depth": (extent[3] - extent[1]) * scale_y,
                           "angle": math.atan2(m[1], m[0])})
                # An ATTRIB is text on the sheet: the title block's project name, the drawing
                # number, the scale. It is emitted once, with the matrix of the placement it
                # belongs to - placed with the parent transform it landed where the insert would
                # have been if it were not rotated or scaled - and it stays on its OWN layer,
                # because moving it to the insert's would move it between sheets. It used to be
                # emitted here and walked again below, which is why one attribute came out twice.
                for tag, value, child in attrib_children:
                    self.attribs += 1
                    # An ATTRIB's own 10/20 are already in the space the INSERT is placed
                    # in - the file writes the attribute's world position - so only the
                    # parent transform applies to it. Applying this insert's own matrix as
                    # well moved every attribute value twice its distance from the origin: on
                    # 26-3, `E438E/A1` reading +18.00 was drawn at (38224.7, 38326.7) while
                    # its own INSERT stayed at (18987.7, 19130.8).
                    placed = _apply(transform, (child.num(10), child.num(20)))
                    self.emit({"type": "text", "layer": _layer_of(child, layer),
                               "handle": f"{key}/A{self.attribs}",
                               "parent": key, "pts": [placed], "text": value,
                               "height": child.num(40, 0.0) or None,
                               "rotation": child.num(50, 0.0),
                               "attrib_tag": tag, "attrib_of": (r.first(5, "") or "").strip(),
                               "empty": not value})
                if depth < MAX_DEPTH:
                    self.walk(records, m, key, own_layer, depth + 1,
                              frozenset(tag for tag, value in attributes.items() if value))


def records_of_text(text: str) -> dict:
    """Group-0 record counts by type, from DXF text: the file's own, or a converter's."""
    counts, section, named = {}, None, False
    structural = {"BLOCK", "ENDBLK", "SECTION", "ENDSEC", "EOF", "TABLE", "ENDTAB", "CLASS"}
    stream = io.StringIO(text)
    for code_line in stream:
        value_line = next(stream, "")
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


class OutOfMemory(Unreadable):
    """A read that went past the machine's memory, named with the numbers that say so.

    The same refusal shape every other refusal has (`reason`), plus the three numbers a person
    can act on: what the process was holding, what the machine had, and the record it was on.
    A file that is killed by the kernel says none of that, and "killed" is not a refusal.
    """

    def __init__(self, message, needed_mb, available_mb, at_record):
        super().__init__(message)
        self.reason = "out_of_memory"
        self.needed_mb = needed_mb
        self.available_mb = available_mb
        self.at_record = at_record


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


def _converter_mark(raw: bytes):
    """The mark in the bytes that says a converter wrote this file, or None.

    The suffix says what a file is, not who wrote what is inside it: a DXF that dwg2dxf produced
    is still a .dxf, and asking the file's name which program wrote it answered `dxf_header` for
    a converter's own output - so the one rule the field exists for did not fire on the case it
    was written for. LibreDWG writes a 999 comment with its name at the top of the file.
    """
    for needle in (b"LibreDWG", b"libredwg", b"dwg2dxf"):
        if needle in raw:
            return needle.decode()
    return None


#: What the record stream is reading, and how many records it has walked in this process. The
#: live memory check lives in `_records` because every pass of every read goes through it, so a
#: guard placed there cannot be bypassed by a caller that reaches the parser directly - which is
#: what `build_model` does (`_read_any` -> `read_dxf`), and what let مشروع متحف 2 (26.7 MB) be
#: killed by the kernel at 1.9 GB on a 1992 MB machine with no message at every entity ceiling
#: tried (600,000 / 2,000,000 / 5,000,000). The estimate is still taken below, before the parse;
#: this is the check that holds when the estimate is wrong, and on this corpus it is wrong by up
#: to 6.8x (peak RSS per MB of DXF: median 22.8x, p90 64.6x, max 162.4x over 181 files).
_WALK = {"name": None, "records": 0}


def read_dxf(path, unitless_mm: float = 1.0, max_bytes: int | None = None) -> dict:
    path = Path(path)
    _WALK["name"] = path.name
    _WALK["records"] = 0
    # No ceiling: a file is read when the machine has the memory for it, and the estimate that
    # decides that is taken below, on the DXF that will actually be parsed.
    cap = max_bytes
    size = path.stat().st_size
    if cap is not None and size > cap:
        raise Unreadable(f"file is {size / (1024 * 1024):.1f} MB and the ceiling is "
                         f"{cap / (1024 * 1024):g} MB")
    # The hash is taken in chunks and the bytes are never held for it: on a 28 MB DXF the copy
    # kept only to be hashed was a second copy of the file alive at the moment the parse needed
    # its own. The digest is the same number either way.
    digest_hash = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest_hash.update(chunk)
    digest = digest_hash.hexdigest()
    converted = path.suffix.lower() == ".dwg"
    raw = _dwg_to_dxf(path) if converted else path.read_bytes()
    if cap is not None and converted and len(raw) > cap:
        # The DWG was under the ceiling and the DXF it became is not: this is the measured
        # failure (19-.dwg, 9.6 MB, becomes 59 MB) and it is named with both sizes.
        raise Unreadable(f"{path.name} is {size / (1024 * 1024):.1f} MB of DWG and converts to "
                         f"{len(raw) / (1024 * 1024):.1f} MB of DXF, above the "
                         f"{cap / (1024 * 1024):g} MB this build parses in one go")
    # What this file is expected to need, against what the machine says it has: a message with
    # both numbers rather than a ceiling with one. A DWG is measured after conversion, because
    # the DXF is what the reader holds.
    try:
        from ...reader import limits as _limits
        refusal = _limits.memory_estimate(path.name, len(raw))
    except Exception:
        refusal = None
    if refusal is not None:
        _needed, _available, _message = refusal
        raise Unreadable(_message)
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
    # Who wrote this file, asked of the bytes before they are freed: the suffix says what a file
    # is, not who wrote what is inside it.
    converter_mark = _converter_mark(raw)
    del raw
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
    # Only the records a fill can point at are kept by handle; see `_referenced_handles`.
    referenced_handles = _referenced_handles(text)
    entities_by_handle = {}
    # Pass one: the header's units, the blocks, and (for a DWG) the converter's own record
    # counts. The blocks are what an INSERT is drawn by, so they have to be in hand before
    # the entities that reference them are read - and they are small next to the entities.
    for r in _records(text):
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
            if entity_handle and entity_handle in referenced_handles:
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
            # The definitions are not built here. Their records are the bulk of a drawing file
            # and most definitions are never placed, so the blocks are built from the text after
            # this pass (`_block_slices`) and read when an INSERT asks for one. What this pass
            # keeps is the counts and the handle of anything a fill may point at, which is two
            # values per record instead of a record.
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
                block = {"name": name, "count": 0, "ordinal": 0}
            elif r.kind == "ENDBLK" and block:
                block = None
            elif block is not None:
                block["count"] += 1
                block["ordinal"] += 1
                if r.kind in entity_kinds:
                    definition_entities += 1
                    # A hatch inside a block names its boundary with handles too, and those
                    # handles point at records that live in the block, not in ENTITIES. The map
                    # covers both so a fill inside a legend is not lost. The position is kept,
                    # not the record: `_LazyRecord` reads it out of the block's own text when
                    # the fill asks for it.
                    inner_handle = (r.first(5, "") or "").strip().upper()
                    if inner_handle and inner_handle in referenced_handles:
                        entities_by_handle.setdefault(
                            inner_handle, ("block", block["name"], block["ordinal"] - 1))
    # The definitions themselves, from the text rather than from records: the span each one
    # occupies and the number of records in it. A name with no group 2 or 3 is resolved from the
    # BLOCK_RECORD table by owner handle, which pass one has already read.
    for entry in _block_slices(text):
        name = entry["name"] or block_record_names.get(entry["owner"], "")
        if not name:
            continue
        if name in blocks:
            block_collisions[name] = block_collisions.get(name, 1) + 1
            block_records_lost += len(blocks[name][1])
        blocks[name] = (entry["base"],
                        _BlockRecords(text, entry["start"], entry["end"],
                                      sum(entry["kinds"].values())))
    for handle, value in list(entities_by_handle.items()):
        if isinstance(value, tuple) and len(value) == 3 and value[0] == "block":
            entities_by_handle[handle] = _LazyRecord(blocks, value[1], value[2])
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
        for prim in expander.out[before:]:
            handle = prim.get("handle")
            if handle and handle in seen_handles:
                continue
            if handle:
                seen_handles.add(handle)
            kept.append(prim)
        expander.out[before:] = kept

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
    # A HATCH's own record carries no layout name (410) in this file, so every one of 26-3's 280
    # fills said it belonged to no sheet while the boundary primitive it emitted knew the sheet it
    # was drawn on: sheet A01 has six fills and read none. The fill takes the place of its own
    # boundary - the same chain, not a second rule.
    prim_place = {}
    for prim in expander.out:
        handle = (prim.get("handle") or "").strip().upper()
        if handle and prim.get("layout"):
            prim_place[handle] = (prim["layout"], prim.get("space") or "model")
    for region in expander.hatch_regions:
        if region.get("layout"):
            continue
        for handle in ((region.get("boundary_handles") or [])
                       + (region.get("line_handles") or [])):
            place = prim_place.get(handle.strip().upper())
            if place:
                region["layout"], region["space"] = place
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
    library_only = False
    if not expander.out:
        # A drawing whose entity section is empty can still be a whole file: eval2-12 places
        # nothing and carries 753 definitions holding 15,811 entities. Refusing it as "no
        # readable entities (is this an ASCII DXF?)" asks whether the file is broken when the
        # answer is that it is a symbol library. The definitions are counted below, named in the
        # blocks summary, and the drawing comes back empty rather than refused.
        # A record written before the first BLOCK record belongs to no block at all: it is a
        # malformed file's leftovers, not a definition. Counting it as `defined` is how eval-04
        # came back as an empty symbol library instead of a malformed drawing.
        loose = _entities_written_into_blocks(path)
        if loose:
            raise Unreadable(
                f"{path.name}: ENTITIES is empty and {loose} entities are written straight "
                "into the BLOCKS section, ahead of the first BLOCK record: the file is "
                "malformed, so the entities it draws belong to no model space (LibreDWG 0.13.3 "
                "writes DXF this way). Re-save the drawing with a CAD program, or read the DWG "
                "it came from")
        defined = sum(len(records) for _base, records in blocks.values()
                      if records) if isinstance(blocks, dict) else 0
        if defined:
            library_only = True
        else:
            if converted:
                # A DWG that converts to a DXF with an empty ENTITIES section is not an empty
                # drawing: LibreDWG writes a large file, exits 0, and hands over nothing, while
                # dwgread reads tens of thousands of objects from the same bytes. Calling that
                # an empty file hides a converter failure behind a drawing that looks blank.
                raise Unreadable(f"{path.name}: the converter produced a DXF with no entities "
                                 "in ENTITIES - converter_loss, not an empty drawing")
            if binary:
                # The file carried the binary signature and the group stream after it produced
                # nothing. Asking whether it is an ASCII DXF sends the reader to a question the
                # file already answered.
                raise Unreadable(f"{path.name}: a binary DXF with no readable entities - the "
                                 "binary signature is there and the group stream after it is not")
            raise Unreadable(f"{path.name}: no readable entities (is this an ASCII DXF?)")
    scale = mm_per_unit(insunits)
    assumed = scale is None
    # Where the system came from. A DWG carries no $MEASUREMENT of its own - measured on three
    # of them - and dwg2dxf writes one into the DXF it produces. Judging a drawing by a variable
    # the converter wrote is judging the converter, not the drawing, so a converter-written value
    # is recorded, shown, and never decides the unit.
    written_by_converter = bool(converted or converter_mark)
    measurement_source = ("absent" if measurement is None
                          else "converter" if written_by_converter else "dxf_header")
    if scale is None and measurement == 1 and measurement_source == "dxf_header":
        # No $INSUNITS, but the file itself says it is metric: millimetres, and the reason is
        # recorded rather than left as an assumption with no source.
        scale = 1.0
    scale = scale or unitless_mm
    # A sheet is not drawn in the model's unit. Paper space is already in paper units (mm for
    # $PLOTPAPERUNITS=1), and multiplying it by the model scale a second time put a 1,643 mm
    # title block at 1,643,863 mm, 1000x too big, while the layout's own viewports stayed in
    # paper millimetres at 1,293-1,399. The sheet and its windows then could not be drawn in one
    # space and the title block fell off the page. The two spaces are converted separately, and
    # both factors are reported so the next reader never has to guess which one a number used.
    # A paper space that declares no unit is a sheet in millimetres, and that is the DXF
    # convention rather than a guess about this file. It is kept, and it is printed: an
    # assumption a reader can see is not the same thing as one it has to trust.
    paper_unit_assumed = 25.4 if plot_paper_units == 0 else None
    paper_scale = paper_unit_assumed if paper_unit_assumed is not None else 1.0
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
    # Three separate things, because a file can declare one unit and draw in another: what the
    # header says, what the geometry was read as, and the factor between them. 26-3 declares
    # metres ($INSUNITS 6) and every one of its 560 dimensions states a value 1000 times the
    # distance between its own two points - the file's own numbers disagree, and that is a
    # conflict to record, not to smooth over. A file that states no unit at all is not a file in
    # metres: the absence is its own answer, and the unit is inferred and says so.
    _unit = {"declared": ({"insunits": insunits, "measurement": measurement,
                           "source": measurement_source} if insunits is not None else None),
             "declared_absent_reason": (None if insunits is not None else
                                        "the file states no $INSUNITS, so the unit is not "
                                        "declared; it is inferred from the geometry and the "
                                        "factor it was read at, and it is recorded as inferred"),
             "effective": "mm",
             "factor_to_mm": scale}
    return {"file": path.name, "sha256": digest, "insunits": insunits, "binary": binary,
            "measurement": measurement, "measurement_source": measurement_source,
            "units_assumed": assumed, "scale_mm": scale, "unit": _unit,
            "extmin": extents.get("extmin"), "extmax": extents.get("extmax"),
            "paper_scale_mm": paper_scale,
            "plot_paper_units": plot_paper_units,
            "plot_paper_unit_assumed": paper_unit_assumed,
            # Annotations are kept apart from the geometry, named by what they are: a dimension
            # carries the number it measures, and none of the three is a wall, a room or a solid.
            # They stay in the record - a sheet without its dimensions is not the sheet - but not
            # in `entities`, where every consumer counts building geometry.
            "entities": [e for e in expander.out if not e.get("annotation")],
            "annotations": [{"type": e["annotation"], "layer": e.get("layer"),
                             **({"measurement": round(_dimension_measurement(e),
                                                      expander.ANNOTATION_DECIMALS_MM)}
                                if e["annotation"] == "dimension" else {})}
                            for e in expander.out
                            if e.get("annotation") == "dimension"] + list(expander.annotations),
            # The shapes the annotations draw - a dimension's extension lines, dimension line,
            # arrows and text; a hatch's pattern; a leader's line. They are not building
            # geometry and they are not in `entities`, but a drawing shown without its
            # dimensions is not the drawing: this is the layer a page draws on top, each shape
            # carrying its `parent` (the record it belongs to) and the layer the file wrote.
            "annotation_graphics": [e for e in expander.out if e.get("annotation")],
            # The rounding applied to every measured number in the ledger, named so a number
            # that was rounded is never read as a number that was measured to that digit.
            "annotation_rounding": {"decimals_mm": expander.ANNOTATION_DECIMALS_MM,
                                    "applied_to": ["measure", "area"]},
            "exit_code": EXIT_READ,
            "unsupported": dict(sorted(expander.unsupported.items())),
            "unsupported_records": list(expander.unsupported_records),
            "ignored": dict(sorted(expander.ignored.items())),
            "read_by_kind": dict(sorted(expander.read_by_kind.items())),
            "block_names": sorted(expander.block_names),
            "layouts": read_layouts,
            # A drawing past the entity guard is reported, not refused: the number says the
            # drawing is bigger than the guard, and the memory is what stops a read.
            "entity_guard": dict(expander.guard),
            "hatch": {"boundaries": expander.hatch_counts["boundaries"],
                      "lines_generated": expander.hatch_counts["lines_generated"],
                      "hatches_capped": expander.hatch_counts["capped"],
                      "line_budget": expander.hatch_counts.get("line_budget"),
                      "fills_left_without_lines":
                          expander.hatch_counts.get("fills_left_without_lines", 0),
                      "records_without_boundary":
                          expander.hatch_counts["records_without_boundary"],
                      "regions": expander.hatch_regions},
            "unused_block_records": dict(sorted(unused_blocks.items(), key=lambda kv: -kv[1])),
            # A DWG is decoded by dwg2dxf first, so these are the converter's records, not the
            # DWG container's: the container declares no per-type count of its own.
            "records": dict(sorted(counted.items())) if counted is not None else None,
            "text_decoder": text_decoder,
            "records_source": (f"converted DXF from dwg2dxf ({_converter_version(shutil.which('dwg2dxf') or 'dwg2dxf')})"
                               if converted else
                               (f"converted DXF: the file names {converter_mark} in its own header"
                                if converter_mark else "the file itself")),
            "converter_mark": converter_mark,
            "expansion": {"max_depth": expander.max_depth, "blocks_expanded": expander.expanded,
                          "depth_cap": MAX_DEPTH,
                          "inserts_not_expanded_at_the_depth_cap": expander.depth_capped,
                          "inserts_not_expanded_handles": list(expander.depth_capped_handles),
                          "distinct_blocks": len(expander.block_names)},
            # The block table in numbers: what is defined, what those definitions hold, what
            # the drawing actually places, and what was drawn from them.
            "library_only": library_only,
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
                       "attdefs_not_drawn": expander.attdefs_not_drawn,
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
                                    "unit", "unsupported")} | {
        "entity_count": len(drawing["entities"]), "layers": dict(sorted(layers.items())), "types": kinds}


def _layouts(records) -> list:
    """The sheets: name, tab order, paper size, the block that holds their contents.

    A LAYOUT object writes its plot settings first and its own name and block last, so the name
    is the last code 1 and the block is the last code 330 - reading the first of either gives
    the plotter's name and the dictionary. The layout whose block is `*Model_Space` is not a
    sheet: it is the model, and it is left out.
    """
    # A sheet is described by three record kinds out of the tens of thousands a drawing holds.
    # `list(records)` built the whole file's records in memory to find them - on a 60 MB DXF that
    # is the single allocation that put the read over the top, and it was made for the sake of
    # three kinds. The stream is filtered as it goes: the same records, and only the ones asked for.
    wanted = ("LAYOUT", "DICTIONARY", "BLOCK_RECORD")
    records = [record for record in records if record.kind in wanted]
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


def _dimension_measurement(record):
    """What a dimension measures, in the model's own unit.

    Group 42 is the number the drawing states and it carries the dimension's own scale factor
    (DIMLFAC), so it is not a length in the model. When it is absent or zero, the distance
    between the two points the dimension runs between is the measurement - and those points
    have already been scaled to the model's unit by the time this is read.
    """
    stated = record.get("measure") or 0.0
    points = record.get("pts") or []
    if len(points) == 2:
        drawn = math.hypot(points[1][0] - points[0][0], points[1][1] - points[0][1])
        if not stated:
            return drawn
        # A stated number that disagrees with the drawing is the drawing's own scale factor; the
        # drawn distance is what is measured, and the stated one is kept beside it.
        return drawn
    return stated


def _polygon_area(points):
    """The area a closed boundary encloses, by the shoelace formula. Zero for a line."""
    if len(points) < 3:
        return 0.0
    total = 0.0
    for index, point in enumerate(points):
        nxt = points[(index + 1) % len(points)]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return abs(total) / 2.0
