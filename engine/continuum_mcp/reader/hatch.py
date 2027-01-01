# SPDX-License-Identifier: GPL-3.0-or-later
"""A HATCH record -> the lines its pattern puts inside its boundary.

A solid fill has no lines: it is a region, and drawing it as a grey band is the renderer's
choice, not the drawing's. A patterned hatch (ANSI31, ANSI33, ...) is a set of straight lines
at an angle, and the record carries the whole definition: the pattern's own lines (angle, base
point, offset between lines), the pattern scale and the rotation applied to all of it. So the
lines are generated from what the record says, not from a table of pattern names, and a pattern
this reader has never seen still comes out right.

Nothing here guesses: a record with no pattern lines produces no lines, and the caller reports
that as a solid fill rather than as a hatch whose pattern was lost.
"""
import math


def _first(data, code, default=None):
    for key, value in data:
        if key == code:
            return value
    return default


def _bulge_points(points, bulges):
    """A bulged boundary is an arc; it is walked as short chords, the same way an ARC is."""
    out = []
    for index, point in enumerate(points):
        out.append(point)
        bulge = bulges[index] if index < len(bulges) else 0.0
        if not bulge or index + 1 >= len(points):
            continue
        nxt = points[index + 1]
        chord = math.dist(point, nxt)
        if chord <= 0:
            continue
        sweep = 4.0 * math.atan(bulge)
        radius = chord / (2.0 * math.sin(abs(sweep) / 2.0))
        mx, my = (point[0] + nxt[0]) / 2.0, (point[1] + nxt[1]) / 2.0
        dx, dy = nxt[0] - point[0], nxt[1] - point[1]
        length = math.hypot(dx, dy) or 1.0
        sign = 1.0 if sweep > 0 else -1.0
        h = math.sqrt(max(0.0, radius * radius - (chord / 2.0) ** 2))
        cx = mx - sign * (-dy / length) * h
        cy = my - sign * (dx / length) * h
        start = math.atan2(point[1] - cy, point[0] - cx)
        steps = max(2, int(abs(sweep) / (math.pi / 18.0)))
        for step in range(1, steps):
            angle = start + sweep * step / steps
            out.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return out


# The codes an edge of an edge-based boundary path carries, and where one edge stops. 75/76/78
# open the pattern definition, so an edge that reached them has reached the end of its path.
_EDGE_FIELDS = (10, 20, 11, 21, 40, 50, 51, 73, 74, 94, 95, 96, 97, 42, 12, 22, 13, 23)
_EDGE_STOPS = (91, 93, 97, 75, 76, 78)


def _one_edge(data, index, size):
    """One edge of an edge-based path: its type (72), the codes it carries, the next index."""
    kind, fields = None, []
    while index < size:
        code, value = data[index]
        if code == 72:
            if kind is None:
                kind = int(float(value))
                index += 1
                continue
            break
        if code in _EDGE_STOPS or code not in _EDGE_FIELDS:
            break
        fields.append((code, float(value)))
        index += 1
    return (1 if kind is None else kind), fields, index


def _edge_points(kind, fields):
    """The points one edge contributes, in the order it is walked.

    A line is its two ends. An arc is its centre, its radius and the sweep between its two
    angles, walked as short chords the way an ARC record is. An ellipse is its centre, its
    major axis and the ratio between the axes, walked the same way. A spline edge is left
    alone: a curve this reader has not measured is not a curve it invents, and the boundary
    it belongs to keeps whatever the other edges of the same path give it.
    """
    def first(code, default=0.0):
        for key, value in fields:
            if key == code:
                return value
        return default

    def pairs(code_x, code_y):
        xs = [value for key, value in fields if key == code_x]
        ys = [value for key, value in fields if key == code_y]
        return list(zip(xs, ys))

    if kind == 1:
        points = []
        start, end = pairs(10, 20), pairs(11, 21)
        if start:
            points.append(start[0])
        if end:
            points.append(end[0])
        return points
    if kind in (2, 3):
        centre = pairs(10, 20)
        if not centre:
            return []
        cx, cy = centre[0]
        start = math.radians(first(50))
        end = math.radians(first(51))
        sweep = end - start
        if first(73, 1.0) == 0.0 and sweep > 0:
            sweep -= 2.0 * math.pi
        elif first(73, 1.0) != 0.0 and sweep < 0:
            sweep += 2.0 * math.pi
        steps = max(2, int(abs(sweep) / (math.pi / 18.0)))
        points = []
        if kind == 2:
            radius = first(40)
            if radius <= 0:
                return []
            for step in range(steps + 1):
                angle = start + sweep * step / steps
                points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
            return points
        axis = pairs(11, 21)
        if not axis:
            return []
        ax, ay = axis[0][0] - cx, axis[0][1] - cy
        major = math.hypot(ax, ay)
        minor = major * first(40, 1.0)
        if major <= 0:
            return []
        turn = math.atan2(ay, ax)
        for step in range(steps + 1):
            angle = start + sweep * step / steps
            x = major * math.cos(angle)
            y = minor * math.sin(angle)
            points.append((cx + x * math.cos(turn) - y * math.sin(turn),
                           cy + x * math.sin(turn) + y * math.cos(turn)))
        return points
    return []


def parse(data):
    """The record, in the order DXF writes it: boundary paths first, then the pattern."""
    loops, pattern_lines = [], []
    index, size = 0, len(data)
    while index < size and data[index][0] != 91:
        index += 1
    if index < size:
        count = int(float(data[index][1]))
        index += 1
        for _ in range(count):
            flag = None
            if index < size and data[index][0] == 92:
                flag = int(float(data[index][1]))
                index += 1
            # 72/73 and the entity pointers sit between a path's flags and its vertex count.
            while index < size and data[index][0] not in (93, 91):
                index += 1
            if index < size and data[index][0] == 93:
                vertices = int(float(data[index][1]))
                index += 1
            else:
                break
            # 92's bit 2 is the polyline form: 93 counts vertices, each a 10/20 pair with its
            # bulge. Without that bit 93 counts EDGES, and a line edge is written 72 (its
            # type), then 10/20 for its start and 11/21 for its end. Reading an edge path as
            # vertices took the edge type 72 for a bulge and stopped at the first 11, so a fill
            # whose boundary was written that way produced no loop at all: an ezdxf ANSI31 on a
            # plain rectangle came back with its region and none of its lines.
            if flag is not None and not (flag & 2):
                points = []
                for _edge in range(vertices):
                    kind, fields, index = _one_edge(data, index, size)
                    for point in _edge_points(kind, fields):
                        if not points or points[-1] != point:
                            points.append(point)
                if len(points) >= 3:
                    loops.append(points)
                if index < size and data[index][0] == 97:
                    sources = int(float(data[index][1]))
                    index += 1 + sources
                continue
            points, bulges = [], []
            for _vertex in range(vertices):
                x = y = None
                bulge = 0.0
                # One vertex is a 10/20 pair, optionally followed by its bulge. The pair ends at
                # the 20: reading on past it merges the next vertex into this one.
                while index < size and data[index][0] in (10, 20, 72, 42):
                    code, value = data[index]
                    if code == 10:
                        x = float(value)
                    elif code == 20:
                        y = float(value)
                        index += 1
                        break
                    elif code in (72, 42):
                        bulge = float(value)
                    index += 1
                while index < size and data[index][0] in (72, 42):
                    bulge = float(data[index][1])
                    index += 1
                if x is None or y is None:
                    break
                points.append((x, y))
                bulges.append(bulge)
            if points:
                loops.append(_bulge_points(points, bulges) if any(bulges) else points)
            if index < size and data[index][0] == 97:
                sources = int(float(data[index][1]))
                index += 1 + sources
    while index < size and data[index][0] != 78:
        index += 1
    if index < size:
        lines = int(float(data[index][1]))
        index += 1
        for _ in range(lines):
            angle = base_x = base_y = offset_x = offset_y = 0.0
            while index < size and data[index][0] in (53, 43, 44, 45, 46, 79, 49):
                code, value = data[index]
                if code == 53:
                    angle = float(value)
                elif code == 43:
                    base_x = float(value)
                elif code == 44:
                    base_y = float(value)
                elif code == 45:
                    offset_x = float(value)
                elif code == 46:
                    offset_y = float(value)
                index += 1
            pattern_lines.append({"angle_deg": angle, "base": (base_x, base_y),
                                  "offset": (offset_x, offset_y)})
    return {
        "name": (_first(data, 2, "") or "").strip(),
        "solid": (_first(data, 70, "0") or "0").strip() == "1",
        "scale": float(_first(data, 41, 1.0) or 1.0),
        "angle_deg": float(_first(data, 52, 0.0) or 0.0),
        "double": (_first(data, 77, "0") or "0").strip() not in ("", "0"),
        "loops": loops,
        "pattern_lines": pattern_lines,
    }


def _edges(polygon):
    """A polygon as (x, y, ex, ey) edges, computed once and reused by every generated line."""
    return [(start[0], start[1], polygon[(index + 1) % len(polygon)][0] - start[0],
             polygon[(index + 1) % len(polygon)][1] - start[1])
            for index, start in enumerate(polygon)]


def _hits_on_edges(edges, ox, oy, dx, dy):
    """Where the line through (ox, oy) along (dx, dy) crosses a set of edges, sorted."""
    hits = []
    for sx, sy, ex, ey in edges:
        denominator = dx * ey - dy * ex
        if denominator > -1e-12 and denominator < 1e-12:
            continue
        t = ((sx - ox) * ey - (sy - oy) * ex) / denominator
        u = ((sx - ox) * dy - (sy - oy) * dx) / denominator
        if -1e-9 <= u <= 1 + 1e-9:
            hits.append(t)
    hits.sort()
    return hits


def _intersections(polygon, origin, direction):
    """Where a line crosses a closed polygon, as distances along the line."""
    ox, oy = origin
    dx, dy = direction
    hits = []
    for index, start in enumerate(polygon):
        end = polygon[(index + 1) % len(polygon)]
        ex, ey = end[0] - start[0], end[1] - start[1]
        denominator = dx * ey - dy * ex
        if abs(denominator) < 1e-12:
            continue
        t = ((start[0] - ox) * ey - (start[1] - oy) * ex) / denominator
        u = ((start[0] - ox) * dy - (start[1] - oy) * dx) / denominator
        if -1e-9 <= u <= 1 + 1e-9:
            hits.append(t)
    return sorted(hits)


def generate(loops, pattern_lines, scale=1.0, angle_deg=0.0, double=False, limit=4000):
    """The pattern's lines, clipped to the boundary: even-odd pairing of the crossings."""
    return list(generate_iter(loops, pattern_lines, scale, angle_deg, double, limit))


def generate_iter(loops, pattern_lines, scale=1.0, angle_deg=0.0, double=False, limit=4000):
    """The pattern's lines, clipped to the boundary, yielded one at a time.

    A fill that asks for four thousand lines used to build the whole list before anything was
    drawn, and on a drawing full of fills that list was a hundred and nineteen megabytes of
    transient peak memory - nobody keeps it and everybody pays for it. The lines are the same
    lines; they are simply not all held at once.
    """
    if not loops or not pattern_lines:
        return
    rotation = math.radians(angle_deg)
    cos_r, sin_r = math.cos(rotation), math.sin(rotation)
    scale = scale or 1.0
    emitted = 0
    edge_sets = [_edges(loop) for loop in loops]
    families = []
    for line in pattern_lines:
        angle = math.radians(line["angle_deg"]) + rotation
        families.append((math.cos(angle), math.sin(angle), line))
    if double:
        families = families + [(ux, -uy, line) for ux, uy, line in families]
    for ux, uy, line in families:
        bx, by = line["base"]
        ox, oy = line["offset"]
        step_x = (ox * cos_r - oy * sin_r) * scale
        step_y = (ox * sin_r + oy * cos_r) * scale
        spacing = math.hypot(step_x, step_y)
        if spacing < 1e-9:
            continue
        origin_x = bx * cos_r - by * sin_r
        origin_y = bx * sin_r + by * cos_r
        # Where the boundary actually sits along this family's normal. Sweeping a capped
        # count of lines from the pattern's own base drew nothing whenever the fill sat far
        # from that base: a pattern scaled to 0.03 and stepped (-0.255, 0.36) under a vertical
        # line asked for tens of thousands of steps, the cap stopped the sweep a few hundred
        # units in, and every line it drew fell outside the boundary. The 5 patterned fills of
        # the museum drawing came out empty exactly that way. The index is the corner's
        # distance from the base along the normal divided by how far one step advances along
        # that normal - the offset is usually perpendicular to the line and then it is just
        # distance over spacing, but a hatch may step diagonally and dividing by the step's
        # length instead put every line hundreds of units away from the fill.
        advance = step_x * -uy + step_y * ux
        if abs(advance) < 1e-12:
            continue
        across = [((x - origin_x) * -uy + (y - origin_y) * ux) / advance
                  for loop in loops for x, y in loop]
        first = int(math.floor(min(across))) - 1
        last = int(math.ceil(max(across))) + 1
        # A fill whose pattern is fine and whose boundary is far from the pattern's base asks
        # for tens of thousands of lines. Capping that by stopping early drew nothing at all -
        # every line landed outside the boundary - so the cap becomes a stride instead: the
        # pattern is drawn coarser across the whole fill rather than densely in empty space.
        span = last - first + 1
        stride = max(1, int(math.ceil(span / 4000)))
        for index in range(first, last + 1, stride):
            px = origin_x + step_x * index
            py = origin_y + step_y * index
            hits = []
            for edges in edge_sets:
                hits.extend(_hits_on_edges(edges, px, py, ux, uy))
            hits.sort()
            for start, end in zip(hits[0::2], hits[1::2]):
                if end - start <= 1e-6:
                    continue
                yield [(px + ux * start, py + uy * start),
                       (px + ux * end, py + uy * end)]
                emitted += 1
                if limit is not None and emitted > limit:
                    return
