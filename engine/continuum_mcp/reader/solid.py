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


def _wall_faces(wall, height):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    half = wall["thickness"] / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length * half, dx / length * half
    a = (x1 + nx, y1 + ny)
    b = (x2 + nx, y2 + ny)
    c = (x2 - nx, y2 - ny)
    d = (x1 - nx, y1 - ny)
    faces = [
        ([(a[0], a[1], height), (b[0], b[1], height), (c[0], c[1], height), (d[0], d[1], height)], (0, 0, 1)),
        ([(a[0], a[1], 0.0), (b[0], b[1], 0.0), (b[0], b[1], height), (a[0], a[1], height)],
         (-dy / length, dx / length, 0.0)),
        ([(b[0], b[1], 0.0), (c[0], c[1], 0.0), (c[0], c[1], height), (b[0], b[1], height)],
         (dx / length, dy / length, 0.0)),
        ([(c[0], c[1], 0.0), (d[0], d[1], 0.0), (d[0], d[1], height), (c[0], c[1], height)],
         (dy / length, -dx / length, 0.0)),
        ([(d[0], d[1], 0.0), (a[0], a[1], 0.0), (a[0], a[1], height), (d[0], d[1], height)],
         (-dx / length, -dy / length, 0.0)),
    ]
    return faces


def solids(model: dict, wall_height: float = 3000.0):
    """Every element of the model as (faces, colour) - the 3D of the 2D, nothing else."""
    out = []
    for wall in model.get("walls") or []:
        out.append((_wall_faces(wall, wall_height), "#d9c9c6", "wall"))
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
        out.append((_box(cx - half, cy - half, 0.0, cx + half, cy + half, wall_height), "#8e7bb0", "column"))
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
                ([(quad[0][0], quad[0][1], 0.0), (quad[1][0], quad[1][1], 0.0),
                  (quad[1][0], quad[1][1], wall_height), (quad[0][0], quad[0][1], wall_height)],
                 (-dy / length, dx / length, 0.0)),
                ([(quad[2][0], quad[2][1], 0.0), (quad[3][0], quad[3][1], 0.0),
                  (quad[3][0], quad[3][1], wall_height), (quad[2][0], quad[2][1], wall_height)],
                 (dy / length, -dx / length, 0.0)),
            ]
            out.append((faces, "#c9761f", "curved wall"))
    for stair in model.get("stairs") or []:
        x0, y0, x1, y1 = stair["bbox"]
        out.append((_box(x0, y0, 0.0, x1, y1, 1000.0), "#b98aa8", "stair"))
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
    wall_height = float(model.get("wall_height") or 3000.0)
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
    # back to front
    for depth, points, colour, shade, kind in sorted(projected, key=lambda p: -p[0]):
        path = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
        red = int(int(colour[1:3], 16) * shade)
        green = int(int(colour[3:5], 16) * shade)
        blue = int(int(colour[5:7], 16) * shade)
        out.append(f'<polygon points="{path}" fill="#{red:02x}{green:02x}{blue:02x}" '
                   f'stroke="#5a5a5a" stroke-width="{span * 0.00035:.1f}" stroke-opacity="0.5"/>')
    if frame:
        counts = model.get("counts") or {}
        title_text = html.escape(title or f"{drawing.name} - 3D from the same model")
        line_one = (f"{counts.get('walls', 0)} walls · {counts.get('plates', 0)} plates · "
                    f"{counts.get('columns', 0)} columns · {counts.get('stairs', 0)} stairs · "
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
