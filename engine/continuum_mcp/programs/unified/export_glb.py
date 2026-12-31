# SPDX-License-Identifier: GPL-3.0-or-later
"""GLB out: the same model, for any 3D viewer, with no CAD program and no licence.

Meshes come from the same geometry the IFC is built from: every element is a footprint
extruded from z0 to z1. The discipline is a node in the hierarchy and a property on the
node, and the ledger travels in the file's own `extras`, so a viewer that reads glTF and
nothing else still shows what is in the building and what could not be read.

glTF is metres by convention; the model is millimetres, so the root node carries a 0.001
scale and every coordinate stays in millimetres in the buffer.
"""
from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

from .contract import DISCIPLINES, ledger

# The glTF asset version is the format's own number: the spec requires "2.0" in
# every file. It is not this product's version, and it is the one version
# literal the guard allows in a product module - by file and by name, below.
GLTF_ASSET_VERSION = "2.0"


LOSSES = ["normals: none are written; a viewer computes flat normals from the triangles",
          "materials: every mesh is drawn in the viewer's default material, so a wall and a "
          "window are the same colour - the element's category and discipline travel in its node "
          "extras, not in a material",
          "history: glTF carries no transaction-time record",
          "class_decision rows: carried as node extras, not as objects",
          "props: source-specific properties are not written",
          "text: TEXT objects are written as points, not as glyphs"]


def _triangulate(points):
    """Ear clipping for a simple polygon; returns index triples into `points`."""
    n = len(points)
    if n < 3:
        return []
    area = sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1] for i in range(n))
    order = list(range(n)) if area > 0 else list(range(n - 1, -1, -1))

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    triangles, guard = [], 0
    while len(order) > 3 and guard < 10 * n:
        guard += 1
        for i in range(len(order)):
            a, b, c = order[i - 1], order[i], order[(i + 1) % len(order)]
            if cross(points[a], points[b], points[c]) <= 0:
                continue
            if any(cross(points[a], points[b], points[p]) >= 0 and cross(points[b], points[c], points[p]) >= 0
                   and cross(points[c], points[a], points[p]) >= 0
                   for p in order if p not in (a, b, c)):
                continue
            triangles.append((a, b, c))
            order.pop(i)
            break
        else:
            break  # a polygon that is not simple: stop rather than emit garbage
    if len(order) == 3:
        triangles.append((order[0], order[1], order[2]))
    return triangles


def _element_mesh(element):
    """Vertices and triangles for one element: the footprint at z0 and at z1."""
    footprint = [(p[0], p[1]) for p in element["footprint"]]
    caps = _triangulate(footprint)
    if not caps:
        return None
    z0, z1 = element["z0"], element["z1"]
    n = len(footprint)
    vertices = [(x, y, z0) for x, y in footprint] + [(x, y, z1) for x, y in footprint]
    indices = []
    for a, b, c in caps:  # bottom, wound the other way
        indices += [a, c, b]
    for a, b, c in caps:  # top
        indices += [n + a, n + b, n + c]
    for i in range(n):  # sides
        j = (i + 1) % n
        indices += [i, j, n + j, i, n + j, n + i]
    return vertices, indices


class GlbError(Exception):
    """A GLB that would not load. Written and named here, rather than reported as a success."""


def check_glb(document_json: dict, index_values) -> None:
    """The structural checks a viewer would fail on, run before the file is called written.

    A GLB used to be written and its manifest returned with a sha256, a mesh count and the word
    "glb" - a success - while every primitive after the first pointed at an accessor that did not
    exist. A file that cannot be opened is not an output, and saying it was written is the same
    defect as a number nobody measured: it is a claim with nothing behind it.
    """
    problems = []
    accessors = document_json.get("accessors") or []
    views = document_json.get("bufferViews") or []
    for mesh in document_json.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            for slot, ref in list((prim.get("attributes") or {}).items()) + [("indices", prim.get("indices"))]:
                if not isinstance(ref, int) or not (0 <= ref < len(accessors)):
                    problems.append(f"mesh {mesh.get('name')!r}: {slot} points at accessor {ref}, "
                                    f"and the file has {len(accessors)}")
    width = {"VEC3": 12, "SCALAR": 4, "VEC2": 8}
    for number, accessor in enumerate(accessors):
        view = views[accessor["bufferView"]] if accessor.get("bufferView") is not None else None
        if view is None:
            problems.append(f"accessor {number}: no bufferView")
            continue
        start = accessor.get("byteOffset", 0)
        need = accessor["count"] * width.get(accessor["type"], 4)
        if start + need > view["byteLength"]:
            problems.append(f"accessor {number}: {need} bytes at offset {start} run past its "
                            f"view's {view['byteLength']}")
    positions = next((a for a in accessors if a.get("type") == "VEC3"), None)
    if index_values and positions is not None and max(index_values) >= positions["count"]:
        problems.append(f"an index is {max(index_values)} and the position accessor holds "
                        f"{positions['count']} vertices")
    if problems:
        raise GlbError("; ".join(problems[:6]))


def write_glb(document: dict, path) -> dict:
    path = Path(path)
    positions, indices, meshes, nodes = [], [], [], []
    by_discipline = {}
    for element in document["elements"]:
        built = _element_mesh(element)
        if not built:
            continue
        vertices, tris = built
        base = len(positions) // 3
        for vertex in vertices:
            positions += [float(v) for v in vertex]
        first_index = len(indices)
        indices += [base + i for i in tris]
        # Every mesh draws its own run of the one index accessor. The accessor number used to be
        # `len(meshes) * 2`, so the second mesh pointed at accessor 2 of two: every primitive
        # after the first referenced an accessor that does not exist, and a viewer that loads
        # the file at all shows the first mesh and nothing else. The index accessor for this
        # mesh is created below, after the buffer is written, and its number is patched in here.
        meshes.append({"name": element["id"],
                       "primitives": [{"attributes": {"POSITION": 0},
                                       "indices": None, "mode": 4}],
                       "index_range": [first_index, len(tris)],
                       "extras": {"id": element["id"], "category": element["category"],
                                  "discipline": element.get("layer", "").split("-")[0],
                                  "layer": element.get("layer"),
                                  "inferred": [f["fact"] for f in element.get("inferred", [])]}})
        discipline = (element.get("layer") or "X-?").split("-")[0]
        by_discipline.setdefault(discipline, []).append(len(meshes) - 1)

    view = bytearray()
    accessors, views = [], []
    offset = 0
    positions_bytes = struct.pack(f"<{len(positions)}f", *positions)
    view += positions_bytes
    views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(positions_bytes), "target": 34962})
    accessors.append({"bufferView": 0, "componentType": 5126, "count": len(positions) // 3, "type": "VEC3",
                      "min": [min(positions[i::3]) for i in range(3)] if positions else [0, 0, 0],
                      "max": [max(positions[i::3]) for i in range(3)] if positions else [0, 0, 0]})
    offset += len(positions_bytes)
    index_bytes = struct.pack(f"<{len(indices)}I", *indices)
    view += index_bytes
    views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(index_bytes), "target": 34963})
    offset += len(index_bytes)
    # One index accessor per mesh, each a byte range of the same view. A single accessor holding
    # every mesh's indices would make every primitive draw the whole building.
    for mesh in meshes:
        first, count = mesh.pop("index_range")
        accessors.append({"bufferView": 1, "byteOffset": first * 4, "componentType": 5125,
                          "count": count, "type": "SCALAR"})
        mesh["primitives"][0]["indices"] = len(accessors) - 1

    node_list = []
    for discipline, mesh_ids in sorted(by_discipline.items()):
        children = []
        for mesh_id in mesh_ids:
            node_list.append({"name": meshes[mesh_id]["extras"]["id"], "mesh": mesh_id})
            children.append(len(node_list) - 1)
        node_list.append({"name": f"{discipline} {DISCIPLINES.get(discipline, '')}".strip(), "children": children})
        root_child = len(node_list) - 1
        by_discipline[discipline] = root_child
    # glTF is Y-up and the model is Z-up. Without this the building loads standing on its side -
    # the plan flat on the ground - and nothing in the file says why. The rotation is -90 degrees
    # about X, as a quaternion: it turns the model's +Z into the viewer's +Y.
    node_list.append({"name": "building", "children": sorted(by_discipline.values()),
                      "scale": [0.001, 0.001, 0.001],
                      "rotation": [-0.7071067811865476, 0.0, 0.0, 0.7071067811865476]})
    scene_root = len(node_list) - 1

    document_json = {
        "asset": {"version": GLTF_ASSET_VERSION, "generator": "continuum-unified", "extras": {
            "schema": document.get("schema"), "project": document["project"]["name"],
            "units": "mm", "ledger": ledger(document),
            "losses": LOSSES}},
        "scene": 0,
        "scenes": [{"nodes": [scene_root]}],
        "nodes": node_list,
        "meshes": meshes,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(view)}],
    }
    check_glb(document_json, indices)
    payload = json.dumps(document_json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    binary = bytes(view) + b"\0" * ((4 - len(view) % 4) % 4)
    total = 12 + 8 + len(payload) + 8 + len(binary)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<4sII", b"glTF", 2, total))
        handle.write(struct.pack("<I4s", len(payload), b"JSON"))
        handle.write(payload)
        handle.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        handle.write(binary)
    manifest = {"schema": document.get("schema"), "format": "glb", "path": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": total,
                "meshes": len(meshes), "vertices": len(positions) // 3, "triangles": len(indices) // 3,
                "nodes": len(node_list), "ledger": ledger(document),
                "losses": LOSSES}
    path.with_suffix(".glb.manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
                                                      encoding="utf-8")
    return manifest
