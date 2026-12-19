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


LOSSES = ["history: glTF carries no transaction-time record",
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
        indices += [base + i for i in tris]
        meshes.append({"name": element["id"],
                       "primitives": [{"attributes": {"POSITION": len(meshes) * 2},
                                       "indices": len(meshes) * 2 + 1, "mode": 4}],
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
    accessors.append({"bufferView": 1, "componentType": 5125, "count": len(indices), "type": "SCALAR"})
    offset += len(index_bytes)

    node_list = []
    for discipline, mesh_ids in sorted(by_discipline.items()):
        children = []
        for mesh_id in mesh_ids:
            node_list.append({"name": meshes[mesh_id]["extras"]["id"], "mesh": mesh_id})
            children.append(len(node_list) - 1)
        node_list.append({"name": f"{discipline} {DISCIPLINES.get(discipline, '')}".strip(), "children": children})
        root_child = len(node_list) - 1
        by_discipline[discipline] = root_child
    node_list.append({"name": "building", "children": sorted(by_discipline.values()), "scale": [0.001, 0.001, 0.001]})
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
