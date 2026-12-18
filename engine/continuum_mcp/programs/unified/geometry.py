# SPDX-License-Identifier: GPL-3.0-or-later
"""2D geometry used by recognition and clash checks. Pure Python, millimetres."""
from __future__ import annotations

import math


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def norm(v):
    return math.hypot(v[0], v[1])


def unit(v):
    length = norm(v)
    return (v[0] / length, v[1] / length)


def area(poly):
    """Signed shoelace area; positive for counter-clockwise."""
    return sum(cross(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))) / 2.0


def ccw(poly):
    return list(poly) if area(poly) >= 0 else list(poly)[::-1]


def bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def centroid(poly):
    return (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))


def run_footprint(start, end, width):
    """Rectangle (CCW) of a straight run of the given width."""
    u = unit(sub(end, start))
    nx, ny = -u[1] * width / 2.0, u[0] * width / 2.0
    return [(start[0] - nx, start[1] - ny), (end[0] - nx, end[1] - ny),
            (end[0] + nx, end[1] + ny), (start[0] + nx, start[1] + ny)]


def is_convex(poly):
    sign = 0
    n = len(poly)
    for i in range(n):
        turn = cross(sub(poly[(i + 1) % n], poly[i]), sub(poly[(i + 2) % n], poly[(i + 1) % n]))
        if abs(turn) > 1e-6:
            if sign and (turn > 0) != (sign > 0):
                return False
            sign = 1 if turn > 0 else -1
    return True


def point_in_polygon(p, poly):
    inside = False
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        if (a[1] > p[1]) != (b[1] > p[1]):
            if p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                inside = not inside
    return inside


def point_segment_distance(p, a, b):
    ab = sub(b, a)
    length2 = dot(ab, ab)
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, dot(sub(p, a), ab) / length2))
    return norm((p[0] - a[0] - ab[0] * t, p[1] - a[1] - ab[1] * t))


def clip_convex(subject, clip):
    """Sutherland-Hodgman: `subject` clipped by the convex polygon `clip`."""
    clip = ccw(clip)
    out = list(subject)
    for i in range(len(clip)):
        a, b = clip[i], clip[(i + 1) % len(clip)]
        edge = sub(b, a)
        points, out = out, []
        for j, p in enumerate(points):
            q = points[(j + 1) % len(points)]
            sp, sq = cross(edge, sub(p, a)), cross(edge, sub(q, a))
            if sp >= 0:
                out.append(p)
            if (sp > 0 > sq) or (sp < 0 < sq):
                t = sp / (sp - sq)
                out.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
        if not out:
            break
    return out


def overlap_area(a, b):
    """Area shared by two simple polygons; at least one must be convex."""
    if is_convex(b):
        shared = clip_convex(a, b)
    elif is_convex(a):
        shared = clip_convex(b, a)
    else:
        raise ValueError("overlap_area needs at least one convex polygon")
    return abs(area(shared)) if len(shared) >= 3 else 0.0


def polygon_distance(a, b):
    if overlap_area(a, b) > 0 or point_in_polygon(a[0], b) or point_in_polygon(b[0], a):
        return 0.0
    best = float("inf")
    for first, second in ((a, b), (b, a)):
        for p in first:
            for i in range(len(second)):
                best = min(best, point_segment_distance(p, second[i], second[(i + 1) % len(second)]))
    return best
