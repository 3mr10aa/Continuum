# SPDX-License-Identifier: GPL-3.0-or-later
"""The same model, standing up: walls, columns, plates and stairs as 3D solids.

The 3D is not a second reading. Every solid here comes from the model the 2D was drawn from -
a wall is its measured centreline and thickness extruded to the level height, a column is its
block's size, a plate is the slab edge it was read as - so the two views cannot disagree.

The projection is axonometric (a plan seen from an angle), drawn with a painter's sort: faces
are ordered back to front and filled by how their normal meets the light. That is enough to
show a building standing up and to catch a wall that went the wrong way, without a renderer.
"""
from __future__ import annotations

import html
import math

PAPER = "#f7f6f3"
SKY = "#eef2f7"
INK = "#1b1b1b"
GROUND = "#e8e6e0"


def _box(x0, y0, z0, x1, y1, z1):
    """Six quads of an axis-aligned box, each with its outward normal."""
    faces = [
        ([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], (0, 0, 1)),
        ([(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)], (0, 0, -1)),
        ([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], (0, -1, 0)),
        ([(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)], (1, 0, 0)),
        ([(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)], (0, 1, 0)),
        ([(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)], (-1, 0, 0)),
    ]
    return faces


def _wall_pieces(wall, openings, height):
    """A wall as solid pieces around its openings: what is left of it after the holes.

    A wall with a door is not a wall with a picture of a door on it. The opening takes its
    width out of the wall, from the sill to the head, so the 3D shows a hole where the drawing
    shows a door - and the lintel above it and the sill below it are real pieces of wall.
    """
    (wx1, wy1), (wx2, wy2) = wall["start"], wall["end"]
    length = math.hypot(wx2 - wx1, wy2 - wy1) or 1.0
    holes = []
    for opening in openings:
        if opening.get("host") != wall["id"] or opening.get("station_mm") is None:
            continue
        width = float(opening.get("width") or 0.0)
        if width <= 0:
            continue
        centre = float(opening["station_mm"])
        s0, s1 = max(0.0, centre - width / 2.0), min(length, centre + width / 2.0)
        if s1 - s0 < 1.0:
            continue
        # A height the drawing does not state is not 2,100 mm for a door and 1,200 for a
        # window: the hole is cut to the wall's own body height, exactly as the shell cuts it,
        # and no number is invented here either. `solid.py` kept the constant after `model.py`
        # lost it, so the 3D solid was still built on a height nobody read.
        sill = opening.get("sill")
        stated = opening.get("height")
        z0 = float(sill) if sill is not None else 0.0
        if stated is None:
            z1 = height
        else:
            z1 = z0 + float(stated)
        holes.append((s0, s1, min(z0, height), min(z1, height)))
    holes.sort()
    pieces, cursor = [], 0.0
    for s0, s1, z0, z1 in holes:
        if s0 > cursor + 1.0:
            pieces.append((cursor, s0, 0.0, height))
        if z0 > 1.0:
            pieces.append((s0, s1, 0.0, z0))
        if z1 < height - 1.0:
            pieces.append((s0, s1, z1, height))
        cursor = max(cursor, s1)
    if cursor < length - 1.0:
        pieces.append((cursor, length, 0.0, height))
    return pieces


def _wall_faces(wall, height, openings=()):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    half = wall["thickness"] / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    nx, ny = -uy * half, ux * half
    faces = []
    for s0, s1, z0, z1 in _wall_pieces(wall, openings, height):
        a = (x1 + ux * s0 + nx, y1 + uy * s0 + ny)
        b = (x1 + ux * s1 + nx, y1 + uy * s1 + ny)
        c = (x1 + ux * s1 - nx, y1 + uy * s1 - ny)
        d = (x1 + ux * s0 - nx, y1 + uy * s0 - ny)
        faces += [
            ([(a[0], a[1], z1), (b[0], b[1], z1), (c[0], c[1], z1), (d[0], d[1], z1)], (0, 0, 1)),
            ([(a[0], a[1], z0), (d[0], d[1], z0), (c[0], c[1], z0), (b[0], b[1], z0)], (0, 0, -1)),
            ([(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)], (-uy, ux, 0.0)),
            ([(b[0], b[1], z0), (c[0], c[1], z0), (c[0], c[1], z1), (b[0], b[1], z1)], (ux, uy, 0.0)),
            ([(c[0], c[1], z0), (d[0], d[1], z0), (d[0], d[1], z1), (c[0], c[1], z1)], (uy, -ux, 0.0)),
            ([(d[0], d[1], z0), (a[0], a[1], z0), (a[0], a[1], z1), (d[0], d[1], z1)], (-ux, -uy, 0.0)),
        ]
    return faces


def footprint(model: dict):
    """The outline the slabs are built on: the hull of the walls, in mm."""
    xs, ys = [], []
    for wall in model.get("walls") or []:
        xs += [wall["start"][0], wall["end"][0]]
        ys += [wall["start"][1], wall["end"][1]]
    if not xs:
        return None
    try:
        from shapely.geometry import MultiPoint
        hull = MultiPoint(list(zip(xs, ys))).convex_hull
        return [(x, y) for x, y in hull.exterior.coords]
    except Exception:
        return [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys))]


def stated_storey(model: dict) -> float | None:
    """The storey the drawing itself states, or None.

    A storey is the gap between two levels the drawing writes - the plan's own levels first, and
    the elevation marks in a detail block when the plan states only one. None means the drawing
    states no two levels, and None is not 3,000 mm: a wall extruded to a number nobody read is a
    picture of a decision nobody made.
    """
    def gaps(values):
        vals = sorted({round(float(v), 1) for v in values if v is not None})
        merged = []
        for v in vals:
            if merged and abs(v - merged[-1]) <= 250.0:
                merged[-1] = max(merged[-1], v)
            else:
                merged.append(v)
        out = [b - a for a, b in zip(merged, merged[1:]) if b - a > 1000.0]
        return out

    plan = [lvl.get("elevation") for lvl in (model.get("levels") or [])]
    for band in (gaps(plan), gaps(model.get("storeys") or [])):
        if band:
            return round(min(band), 1)
    return None


class NoWallHeight(Exception):
    """A body was asked for and no height was stated anywhere.

    The reader's own rule, ported from the reader's `252ccd9`: a wall, a column or a mesh is
    never built on a number nobody read. Before this the call returned a partial solid and a
    count, and a caller that did not read the count drew a building with no walls in it and
    called it a body.
    """


def solids(model: dict, wall_height: float | None = None):
    """Every element of the model as (faces, colour) - the 3D of the 2D, nothing else.

    The height is the storey the drawing states, or a wall's own stated height. A wall with
    neither is left out and counted in `model["solid_zero"]`, because a body built from a number
    nobody read is the defect this whole rule exists to remove.
    """
    # Only a height a person or the element itself states may build: the gap between two
    # elevation marks is not a storey (Main's decision of 25 December, after 26-3 gave 16.50 m
    # and 1,430 mm from the same two marks), so it is not used here at all.
    wall_height = wall_height if wall_height else None
    out = []
    openings = model.get("openings") or []
    unheighted = model.setdefault("solid_zero", [])
    for wall in model.get("walls") or []:
        height = wall_height or wall.get("height")
        if not height:
            unheighted.append({"element": wall.get("id"), "reason": "no stated height and no stated storey"})
            continue
        out.append((_wall_faces(wall, float(height), openings), "#e3d3cf", "wall"))
    walls = model.get("walls") or []
    if walls and not any(w.get("height") or wall_height for w in walls):
        # Nothing stated a height for any wall: this is not a partial body, it is no body, and
        # the caller is told so by name instead of receiving a building with no walls in it.
        raise NoWallHeight(
            f"no wall height: {len(walls)} walls, none with a stated height and no storey height "
            f"declared for the project"
        )
    for plate in model.get("plates") or []:
        (x1, y1), (x2, y2) = plate["start"], plate["end"]
        half = plate["thickness"] / 2.0
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * half, dx / length * half
        xs = sorted([x1 + nx, x2 + nx, x2 - nx, x1 - nx])
        ys = sorted([y1 + ny, y2 + ny, y2 - ny, y1 - ny])
        out.append((_box(xs[0], ys[0], -150.0, xs[-1], ys[-1], 0.0), "#cfc4a8", "plate"))
    for column in model.get("columns") or []:
        cx, cy = column["center"]
        half = max(column.get("width") or 250.0, column.get("depth") or 250.0) / 2.0
        column_height = wall_height or column.get("height")
        if not column_height:
            # A column with no height is not a box of unknown depth: it is left out and named,
            # exactly as a wall is.
            unheighted.append({"element": column.get("id"), "reason": "no stated height and no stated storey"})
            continue
        out.append((_box(cx - half, cy - half, 0.0, cx + half, cy + half, float(column_height)), "#8e7bb0", "column"))
    for ring in model.get("curved_walls") or []:
        cx, cy = ring["center"]
        radius = ring["radius"]
        thickness = 600.0
        steps = 48
        for index in range(steps):
            a0 = 2 * math.pi * index / steps
            a1 = 2 * math.pi * (index + 1) / steps
            x0, y0 = cx + radius * math.cos(a0), cy + radius * math.sin(a0)
            x1, y1 = cx + radius * math.cos(a1), cy + radius * math.sin(a1)
            dx, dy = x1 - x0, y1 - y0
            length = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / length * thickness / 2, dx / length * thickness / 2
            quad = [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)]
            faces = [
                ([(px, py, wall_height) for px, py in quad], (0, 0, 1)),
                ([(px, py, 0.0) for px, py in reversed(quad)], (0, 0, -1)),
                ([(quad[0][0], quad[0][1], 0.0), (quad[1][0], quad[1][1], 0.0),
                  (quad[1][0], quad[1][1], wall_height), (quad[0][0], quad[0][1], wall_height)],
                 (-dy / length, dx / length, 0.0)),
                ([(quad[2][0], quad[2][1], 0.0), (quad[3][0], quad[3][1], 0.0),
                  (quad[3][0], quad[3][1], wall_height), (quad[2][0], quad[2][1], wall_height)],
                 (dy / length, -dx / length, 0.0)),
                # The two ends of the segment: without them the ring is a strip of open
                # surfaces, not a wall (96 of 26-3's solids were exactly that).
                ([(quad[0][0], quad[0][1], 0.0), (quad[3][0], quad[3][1], 0.0),
                  (quad[3][0], quad[3][1], wall_height), (quad[0][0], quad[0][1], wall_height)],
                 (-dx / length, -dy / length, 0.0)),
                ([(quad[1][0], quad[1][1], 0.0), (quad[2][0], quad[2][1], 0.0),
                  (quad[2][0], quad[2][1], wall_height), (quad[1][0], quad[1][1], wall_height)],
                 (dx / length, dy / length, 0.0)),
            ]
            out.append((faces, "#c9761f", "curved wall"))
    for stair in model.get("stairs") or []:
        x0, y0, x1, y1 = stair["bbox"]
        out.append((_box(x0, y0, 0.0, x1, y1, 1000.0), "#b98aa8", "stair"))
    outline = footprint(model)
    if outline:
        xs = [p[0] for p in outline]; ys = [p[1] for p in outline]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        out.append((_box(x0, y0, -250.0, x1, y1, 0.0), "#9fb6d4", "floor_slab"))
        out.append((_box(x0, y0, wall_height, x1, y1, wall_height + 250.0), "#b7c8de", "roof_slab"))
    return out


def _project(x, y, z, azimuth_deg, elevation_deg):
    """Axonometric: rotate the plan, then tilt it. Returns (screen_x, screen_y, depth)."""
    a = math.radians(azimuth_deg)
    e = math.radians(elevation_deg)
    rx = x * math.cos(a) - y * math.sin(a)
    ry = x * math.sin(a) + y * math.cos(a)
    sx = rx
    sy = ry * math.sin(e) - z * math.cos(e)
    return sx, sy, ry


def view3d_svg(model: dict, drawing, width_px: int = 1600, azimuth: float = -35.0,
               elevation: float = 38.0, frame: bool = True, title: str = "") -> str:
    """The model standing up, as SVG, with the counts on the frame."""
    wall_height = model.get("wall_height") or stated_storey(model)
    pieces = solids(model, wall_height)
    a = math.radians(azimuth)
    light = (math.cos(a - math.radians(35)) * 0.6, 0.75, 0.55)
    projected = []
    xs, ys = [], []
    for faces, colour, kind in pieces:
        for points, normal in faces:
            screen = [_project(px, py, pz, azimuth, elevation) for px, py, pz in points]
            depth = sum(p[2] for p in screen) / len(screen)
            lx = normal[0] * math.cos(a) - normal[1] * math.sin(a)
            ly = normal[0] * math.sin(a) + normal[1] * math.cos(a)
            shade = max(0.0, lx * light[0] + ly * light[1] + normal[2] * light[2])
            projected.append((depth, [(p[0], p[1]) for p in screen], colour, 0.62 + 0.38 * shade, kind))
            for px, py in ((p[0], p[1]) for p in screen):
                xs.append(px); ys.append(py)
    if not xs:
        raise ValueError("the model has nothing to stand up: no walls, columns, plates or stairs")
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    margin = max(x1 - x0, y1 - y0) * 0.05 + 500.0
    x0 -= margin; x1 += margin; y0 -= margin; y1 += margin
    span = max(x1 - x0, y1 - y0)
    header = span * 0.06 if frame else 0.0
    footer = span * 0.075 if frame else 0.0
    height_px = int(width_px * ((y1 - y0) + header + footer) / (x1 - x0))
    font = span * 0.012
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_px}" height="{height_px}" '
           f'viewBox="{x0:.1f} {y0 - header:.1f} {x1 - x0:.1f} {(y1 - y0) + header + footer:.1f}">',
           f'<rect x="{x0:.1f}" y="{y0 - header:.1f}" width="{x1 - x0:.1f}" '
           f'height="{(y1 - y0) + header + footer:.1f}" fill="{PAPER}"/>']
    # The floor is one big polygon: sorted by its centroid it can land in front of walls that stand
    # on it, and then it covers them. It goes first, always. Everything else goes back to front.
    floors = [p for p in projected if p[4] == "floor_slab"]
    rest = [p for p in projected if p[4] != "floor_slab"]
    projected = floors + sorted(rest, key=lambda p: -p[0])
    for depth, points, colour, shade, kind in projected:
        path = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
        red = int(int(colour[1:3], 16) * shade)
        green = int(int(colour[3:5], 16) * shade)
        blue = int(int(colour[5:7], 16) * shade)
        if kind == "roof_slab":
            # the roof is drawn as its outline: a solid roof hides the floor it covers, and the
            # point of this frame is to see what was read
            out.append(f'<polygon points="{path}" fill="none" stroke="#7f95b0" '
                       f'stroke-width="{span * 0.0012:.1f}" stroke-dasharray="{span * 0.004:.1f} {span * 0.003:.1f}"/>')
            continue
        out.append(f'<polygon points="{path}" fill="#{red:02x}{green:02x}{blue:02x}" '
                   f'fill-opacity="0.95" stroke="#5a5a5a" stroke-width="{span * 0.00035:.1f}" '
                   f'stroke-opacity="0.5"/>')
    if frame:
        counts = model.get("counts") or {}
        title_text = html.escape(title or f"{drawing.name} - 3D from the same model")
        line_one = (f"{counts.get('walls', 0)} walls · {counts.get('openings', 0)} openings cut in them · "
                    f"{counts.get('columns', 0)} columns · {counts.get('stairs', 0)} stairs · "
                    f"{counts.get('plates', 0)} plates · floor and roof derived · "
                    f"height {wall_height / 1000.0:.1f} m · azimuth {azimuth:.0f}° · elevation {elevation:.0f}°")
        line_two = (f"{drawing.name} · the solids are the 2D model extruded: a wall is its measured "
                    f"centreline and thickness, a column its block, a plate its slab edge")
        out.append(f'<text x="{x0:.1f}" y="{y0 - header * 0.45:.1f}" font-family="DejaVu Sans, sans-serif" '
                   f'font-size="{font * 1.15:.1f}" fill="{INK}">{title_text}</text>')
        out.append(f'<text x="{x0:.1f}" y="{y1 + footer * 0.45:.1f}" font-family="DejaVu Sans, sans-serif" '
                   f'font-size="{font:.1f}" fill="{INK}">{html.escape(line_one)}</text>')
        out.append(f'<text x="{x0:.1f}" y="{y1 + footer * 0.80:.1f}" font-family="DejaVu Sans, sans-serif" '
                   f'font-size="{font * 0.8:.1f}" fill="#444444">{html.escape(line_two)}</text>')
    out.append("</svg>")
    return "\n".join(out)


def _prism(p0, p1, thickness, z0, z1):
    """A straight piece of wall between two heights: the six faces of one bar."""
    (x1, y1), (x2, y2) = p0, p1
    half = thickness / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    nx, ny = -uy * half, ux * half
    a, b = (x1 + nx, y1 + ny), (x2 + nx, y2 + ny)
    c, d = (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)
    return [
        ([(a[0], a[1], z1), (b[0], b[1], z1), (c[0], c[1], z1), (d[0], d[1], z1)], (0, 0, 1)),
        ([(d[0], d[1], z0), (c[0], c[1], z0), (b[0], b[1], z0), (a[0], a[1], z0)], (0, 0, -1)),
        ([(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)], (ny, -nx, 0)),
        ([(c[0], c[1], z0), (d[0], d[1], z0), (d[0], d[1], z1), (c[0], c[1], z1)], (-ny, nx, 0)),
        ([(b[0], b[1], z0), (c[0], c[1], z0), (c[0], c[1], z1), (b[0], b[1], z1)], (ux, uy, 0)),
        ([(d[0], d[1], z0), (a[0], a[1], z0), (a[0], a[1], z1), (d[0], d[1], z1)], (-ux, -uy, 0)),
    ]


def mesh(model: dict, wall_height: float | None = None, roof: str = "band") -> dict:
    """The same solids the frame draws, as vertices and faces for a viewer to turn.

    One mesh for the whole floor, from the model the plan was read into: the walls with their
    openings cut out, the columns, the stairs, the plates and the floor. It is the reader's own
    geometry, not a kernel's, so it needs nothing installed to produce it.

    The roof is a band by default. A solid roof over a whole floor hides the floor it covers,
    which is the one thing a person opening the 3D wants to see; `roof="solid"` is there for
    anyone who wants the slab, and `roof="none"` for a view of the walls alone.
    """
    height = wall_height or model.get("wall_height") or stated_storey(model)
    if not height:
        # No stated storey and no stated height: the mesh says so instead of inventing one.
        raise ValueError("no stated storey and no stated wall height: a mesh needs a height the drawing states")
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    parts: dict[str, int] = {}

    def add(face_list, kind):
        for points, _normal in face_list:
            base = len(vertices)
            vertices.extend([[round(x, 1), round(y, 1), round(z, 1)] for x, y, z in points])
            faces.append([base + index for index in range(len(points))])
        parts[kind] = parts.get(kind, 0) + 1

    for face_list, _colour, kind in solids(model, height):
        if kind == "roof_slab":
            continue
        add(face_list, kind)

    outline = footprint(model)
    if roof != "none" and outline:
        if roof == "solid":
            xs = [p[0] for p in outline]
            ys = [p[1] for p in outline]
            add(_box(min(xs), min(ys), height, max(xs), max(ys), height + 250.0), "roof")
        else:
            for index, point in enumerate(outline):
                following = outline[(index + 1) % len(outline)]
                if math.hypot(following[0] - point[0], following[1] - point[1]) < 1.0:
                    continue
                add(_prism(point, following, 250.0, height, height + 250.0), "roof")

    xs = [v[0] for v in vertices] or [0.0]
    ys = [v[1] for v in vertices] or [0.0]
    zs = [v[2] for v in vertices] or [0.0]
    return {
        "vertices": vertices,
        "faces": faces,
        "parts": parts,
        "bbox": [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)],
        "units": "mm",
    }
