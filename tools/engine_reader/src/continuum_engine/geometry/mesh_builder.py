from __future__ import annotations

import math
from typing import Any

import numpy as np
import trimesh
from shapely import LineString, Point, Polygon
from shapely.ops import triangulate


COLORS = {
    "wall": [190, 90, 80, 255], "floor": [115, 125, 145, 255],
    "stage": [150, 115, 85, 255], "stair": [235, 160, 45, 255],
    "retractable_seating": [55, 105, 190, 255], "court": [205, 205, 205, 255],
    "wall_bars": [90, 150, 160, 255], "equipment": [110, 145, 120, 255],
}


def extrude_polygon(poly: Polygon, z0: float, height: float, *, name: str) -> trimesh.Trimesh:
    """Create a closed prism mesh from a valid Shapely polygon, including holes."""
    if not poly.is_valid or poly.is_empty or poly.area <= 1e-7:
        raise ValueError(f"{name}: footprint polygon is invalid or empty")
    if height <= 0:
        raise ValueError(f"{name}: extrusion height must be positive")

    coords2d: list[tuple[float, float]] = []
    index: dict[tuple[float, float], int] = {}

    def vertex_id(pt: tuple[float, float]) -> int:
        key = (float(pt[0]), float(pt[1]))
        if key not in index:
            index[key] = len(coords2d)
            coords2d.append(key)
        return index[key]

    top_tris: list[tuple[int, int, int]] = []
    for tri in triangulate(poly):
        if poly.covers(tri.representative_point()) and poly.covers(tri):
            pts = list(tri.exterior.coords)[:3]
            ids = [vertex_id(p) for p in pts]
            top_tris.append((ids[0], ids[1], ids[2]))
    if not top_tris:
        raise ValueError(f"{name}: triangulation failed")

    n = len(coords2d)
    verts = [[x, y, z0] for x, y in coords2d] + [[x, y, z0 + height] for x, y in coords2d]
    faces: list[list[int]] = []
    for a, b, c in top_tris:
        faces.append([c, b, a])
        faces.append([a + n, b + n, c + n])

    rings = [poly.exterior, *poly.interiors]
    for ring in rings:
        ring_coords = list(ring.coords)
        for p1, p2 in zip(ring_coords[:-1], ring_coords[1:]):
            a, b = vertex_id(p1), vertex_id(p2)
            # vertex_id calls are already represented in coords2d, but guard against any change.
            n = len(coords2d)
            faces.extend([[a, b, b + n], [a, b + n, a + n]])

    mesh = trimesh.Trimesh(vertices=np.asarray(verts, dtype=float),
                           faces=np.asarray(faces, dtype=np.int64), process=True)
    mesh.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(mesh)
    mesh.metadata["element_name"] = name
    return mesh


def _segment_footprint(a: list[float], b: list[float], thickness: float) -> Polygon:
    line = LineString([a, b])
    if line.length <= 1e-6:
        raise ValueError("wall segment length is zero")
    return line.buffer(thickness / 2.0, cap_style="flat", join_style="mitre")


def build_wall(element: dict[str, Any]) -> list[trimesh.Trimesh]:
    axis = element["axis"]
    a = np.array(axis[0], dtype=float); b = np.array(axis[1], dtype=float)
    length = float(np.linalg.norm(b - a))
    thickness = float(element["thickness_mm"])
    height = float(element["height_mm"])
    base = float(element.get("base_z_mm", 0.0))
    if thickness <= 0 or height <= 0 or length <= 0:
        raise ValueError(f"{element.get('id','wall')}: invalid wall dimensions")

    openings = sorted(element.get("openings", []), key=lambda o: float(o["offset_mm"]))
    spans: list[tuple[float, float, float, float]] = []  # start, end, z-bottom, z-top
    cursor = 0.0
    for op in openings:
        s, w = float(op["offset_mm"]), float(op["width_mm"])
        sill, oh = float(op.get("sill_mm", 0.0)), float(op["height_mm"])
        if s < cursor or w <= 0 or s < 0 or s + w > length or sill < 0 or oh <= 0 or sill + oh > height:
            raise ValueError(f"{element.get('id','wall')}: opening is overlapping or outside the wall")
        if s > cursor: spans.append((cursor, s, 0.0, height))
        if sill > 0: spans.append((s, s+w, 0.0, sill))
        if sill + oh < height: spans.append((s, s+w, sill+oh, height))
        cursor = s + w
    if cursor < length: spans.append((cursor, length, 0.0, height))
    if not openings: spans = [(0.0, length, 0.0, height)]

    direction = (b - a) / length
    result = []
    for i, (s, e, zlo, zhi) in enumerate(spans):
        if e - s <= 1e-6 or zhi - zlo <= 1e-6:
            continue
        p1 = (a + direction * s).tolist(); p2 = (a + direction * e).tolist()
        fp = _segment_footprint(p1, p2, thickness)
        result.append(extrude_polygon(fp, base + zlo, zhi-zlo,
                                      name=f"{element.get('id','wall')}-part-{i}"))
    return result


def _oriented_rect(origin: list[float], direction: list[float], length: float,
                   width: float) -> Polygon:
    d = np.asarray(direction, dtype=float); d /= np.linalg.norm(d)
    n = np.array([-d[1], d[0]])
    o = np.asarray(origin, dtype=float)
    pts = [o-n*width/2, o+d*length-n*width/2,
           o+d*length+n*width/2, o+n*width/2]
    return Polygon([tuple(p) for p in pts])


def build_element(element: dict[str, Any]) -> list[trimesh.Trimesh]:
    kind = element["type"]
    name = element.get("name", element.get("id", kind))
    z = float(element.get("base_z_mm", 0.0))
    out: list[trimesh.Trimesh] = []
    if kind == "wall":
        return build_wall(element)
    if kind in {"floor", "stage"}:
        poly = Polygon(element["polygon"])
        thick = float(element.get("thickness_mm", 1.0))
        out.append(extrude_polygon(poly, z-thick, thick, name=name))
    elif kind == "stair":
        count = int(element["steps"])
        run, rise, width = (float(element[k]) for k in ("total_run_mm", "total_rise_mm", "width_mm"))
        if count < 1 or min(run, rise, width) <= 0: raise ValueError(f"{name}: invalid stair parameters")
        origin = element["origin"]
        direction = element.get("direction", [1, 0])
        for i in range(count):
            fp = _oriented_rect(origin, direction, run/count, width)
            # Move each tread along the flight; each prism rises from the common base.
            d = np.asarray(direction, dtype=float); d /= np.linalg.norm(d)
            shifted = (np.asarray(origin, dtype=float) + d * (run/count*i)).tolist()
            fp = _oriented_rect(shifted, direction, run/count, width)
            out.append(extrude_polygon(fp, z, rise*(i+1)/count, name=f"{name}-step-{i+1}"))
    elif kind == "retractable_seating":
        rows = int(element["rows"]); width = float(element["width_mm"])
        depth = float(element["row_depth_mm"]); rise = float(element["row_rise_mm"])
        origin = element["origin"]; direction = element.get("direction", [1, 0])
        if rows < 1 or min(width, depth, rise) <= 0: raise ValueError(f"{name}: invalid seating parameters")
        d = np.asarray(direction, dtype=float); d /= np.linalg.norm(d)
        for i in range(rows):
            o = (np.asarray(origin, dtype=float) + d*depth*i).tolist()
            fp = _oriented_rect(o, direction, depth, width)
            out.append(extrude_polygon(fp, z, rise*(i+1), name=f"{name}-row-{i+1}"))
    elif kind == "court":
        w, h = float(element["width_mm"]), float(element["length_mm"])
        x, y = element["origin"]
        line_w = float(element.get("line_width_mm", 50.0))
        line_h = float(element.get("line_height_mm", 2.0))
        if min(w, h, line_w, line_h) <= 0:
            raise ValueError(f"{name}: invalid court dimensions")
        for i, (p1,p2) in enumerate([
            ([x,y],[x+w,y]),([x+w,y],[x+w,y+h]),([x+w,y+h],[x,y+h]),([x,y+h],[x,y])]):
            out.append(extrude_polygon(_segment_footprint(p1,p2,line_w), z, line_h, name=f"{name}-boundary-{i}"))
        out.append(extrude_polygon(_segment_footprint([x,y+h/2],[x+w,y+h/2],line_w), z, line_h, name=f"{name}-centre-line"))
        radius = float(element.get("centre_circle_radius_mm", 900.0))
        outer = Point(x+w/2, y+h/2).buffer(radius+line_w/2, quad_segs=48)
        inner_radius = max(0.0, radius-line_w/2)
        ring = outer.difference(Point(x+w/2, y+h/2).buffer(inner_radius, quad_segs=48)) if inner_radius > 0 else outer
        out.append(extrude_polygon(ring, z, line_h, name=f"{name}-centre-circle-ring"))
        # Optional explicit markings; no official sports geometry is silently assumed.
        for i, marking in enumerate(element.get("markings", [])):
            mtype = marking.get("type")
            mw = float(marking.get("line_width_mm", line_w))
            mh = float(marking.get("line_height_mm", line_h))
            mz = float(marking.get("base_z_mm", z))
            if mtype == "line":
                fp = _segment_footprint(marking["points"][0], marking["points"][1], mw)
            elif mtype == "polyline":
                path = LineString(marking["points"])
                fp = path.buffer(mw/2, cap_style="flat", join_style="round")
            elif mtype in {"circle", "arc"}:
                center = marking["center"]; r = float(marking["radius_mm"])
                if mtype == "circle":
                    outer_m = Point(center).buffer(r+mw/2, quad_segs=48)
                    inner_r = max(0.0, r-mw/2)
                    fp = outer_m.difference(Point(center).buffer(inner_r, quad_segs=48)) if inner_r > 0 else outer_m
                else:
                    a0, a1 = math.radians(float(marking["start_angle_deg"])), math.radians(float(marking["end_angle_deg"]))
                    if a1 < a0: a1 += 2*math.pi
                    angles = np.linspace(a0, a1, max(12, int(abs(a1-a0)*r/100)))
                    coords = [[center[0]+r*math.cos(a), center[1]+r*math.sin(a)] for a in angles]
                    fp = LineString(coords).buffer(mw/2, cap_style="flat", join_style="round")
            else:
                raise ValueError(f"{name}: unsupported marking type {mtype}")
            out.append(extrude_polygon(fp, mz, mh, name=f"{name}-marking-{i}"))
    elif kind in {"door", "window"}:
        axis = element["axis"]
        fp = _segment_footprint(axis[0], axis[1], float(element.get("thickness_mm", 50.0)))
        sill = float(element.get("sill_mm", 0.0)) if kind == "window" else 0.0
        height = float(element["height_mm"])
        if height <= 0 or sill < 0:
            raise ValueError(f"{name}: invalid opening component dimensions")
        out.append(extrude_polygon(fp, z+sill, height, name=name))
    elif kind == "equipment":
        poly = Polygon(element["footprint"])
        out.append(extrude_polygon(poly, z, float(element["height_mm"]), name=name))
    elif kind == "wall_bars":
        origin = element["origin"]
        count = int(element["rungs"])
        width = float(element["width_mm"])
        spacing = float(element["spacing_mm"])
        bar_depth = float(element.get("bar_depth_mm", 40.0))
        bar_height = float(element.get("bar_height_mm", 40.0))
        direction = element.get("wall_direction", [1,0])
        if count < 1 or min(width, spacing, bar_depth, bar_height) <= 0:
            raise ValueError(f"{name}: invalid wall-bars parameters")
        for i in range(count):
            fp = _oriented_rect(origin, direction, width, bar_depth)
            out.append(extrude_polygon(fp, z+i*spacing, bar_height, name=f"{name}-rung-{i+1}"))
    else:
        raise ValueError(f"نوع عنصر غير مدعوم في المولد الحالي: {kind}")
    return out
