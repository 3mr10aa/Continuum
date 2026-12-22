"""Export a drawing's model as OBJ + manifest.json: every solid, its size, and what is missing."""
import json, sys, os
from collections import Counter
sys.path.insert(0, '/workspace/ua/engine')
from continuum_mcp.core_geometry import read_drawing
from continuum_mcp.reader import solid as S


def elements_in_order(model):
    out = [("wall", w) for w in model.get("walls") or []]
    out += [("plate", p) for p in model.get("plates") or []]
    out += [("column", c) for c in model.get("columns") or []]
    # A curved wall is emitted as 48 segments, one solid each: the order list has to expand
    # with it, or every solid after it takes the wrong element as its source.
    for ring in model.get("curved_walls") or []:
        out += [("curved_wall", ring)] * 48
    out += [("stair", s) for s in model.get("stairs") or []]
    if S.footprint(model):
        out += [("floor_slab", None), ("roof_slab", None)]
    return out


def bbox(faces):
    xs = [p[0] for f, _ in faces for p in f]
    ys = [p[1] for f, _ in faces for p in f]
    zs = [p[2] for f, _ in faces for p in f]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def watertight(faces):
    """Closed, with the joins counted right.

    A wall with a door is emitted as several boxes glued face to face - the piece left of the
    door, the lintel above it, the piece right of it. Each box is closed, and where two of
    them meet an edge belongs to four faces, not two: counting "two and only two" called every
    wall with an opening open (78 of 26-3's solids) when nothing was. A closed surface has no
    edge with an odd number of faces; that is the test used here.
    """
    edges = Counter()
    for poly, _ in faces:
        n = len(poly)
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            ka = tuple(round(v, 2) for v in a); kb = tuple(round(v, 2) for v in b)
            edges[(ka, kb) if ka <= kb else (kb, ka)] += 1
    return all(v % 2 == 0 for v in edges.values()), sum(1 for v in edges.values() if v % 2)


def write_glb(path, items, out_path):
    """The same solids as the OBJ, as GLB: one mesh per element, one node, one scene."""
    import struct
    positions, meshes = [], []
    for name, faces in items:
        first_vertex = len(positions) // 3
        for poly, _normal in faces:
            for x, y, z in poly:
                positions.extend([x, y, z])
        meshes.append({"name": name, "first": first_vertex,
                       "count": len(positions) // 3 - first_vertex})
    primitives, accessors, views = [], [], []
    blob = bytearray()
    for mesh in meshes:
        chunk = struct.pack("<" + "f" * (mesh["count"] * 3),
                            *positions[mesh["first"] * 3:(mesh["first"] + mesh["count"]) * 3])
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(chunk),
                      "target": 34962})
        blob.extend(chunk)
        accessors.append({"bufferView": len(views) - 1, "componentType": 5126,
                          "count": mesh["count"], "type": "VEC3",
                          "min": [min(positions[mesh["first"] * 3 + i::3]) for i in range(3)],
                          "max": [max(positions[mesh["first"] * 3 + i::3]) for i in range(3)]})
        primitives.append({"attributes": {"POSITION": len(accessors) - 1}})
    doc = {"asset": {"version": "2.0", "generator": "continuum reader"},
           "scene": 0, "scenes": [{"nodes": list(range(len(primitives)))}],
           "nodes": [{"mesh": i, "name": meshes[i]["name"]} for i in range(len(primitives))],
           "meshes": [{"primitives": [primitives[i]]} for i in range(len(primitives))],
           "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(blob)}]}
    while len(blob) % 4:
        blob.append(0)
    json_chunk = json.dumps(doc, separators=(",", ":")).encode()
    while len(json_chunk) % 4:
        json_chunk += b" "
    total = 12 + 8 + len(json_chunk) + 8 + len(blob)
    with open(out_path, "wb") as handle:
        handle.write(struct.pack("<III", 0x46546C67, 2, total))
        handle.write(struct.pack("<II", len(json_chunk), 0x4E4F534A)); handle.write(json_chunk)
        handle.write(struct.pack("<II", len(blob), 0x004E4942)); handle.write(bytes(blob))


def main(path, out_dir):
    answer = read_drawing(path)
    model, counts = answer["model"], answer["counts"]
    height = model.get("wall_height") or 3000.0
    solids = S.solids(model, height)
    order = elements_in_order(model)
    stem = os.path.splitext(os.path.basename(path))[0]
    obj_path = os.path.join(out_dir, stem + ".obj")
    manifest_path = os.path.join(out_dir, stem + ".manifest.json")
    lines, items, offset = [], [], 1
    for index, ((faces, colour, kind), (elem_kind, element)) in enumerate(zip(solids, order), start=1):
        (x0, y0, z0), (x1, y1, z1) = bbox(faces)
        closed, open_edges = watertight(faces)
        name = f"{kind}_{index:04d}"
        lines.append(f"o {name}")
        for poly, _n in faces:
            for p in poly:
                lines.append(f"v {p[0]:.3f} {p[1]:.3f} {p[2]:.3f}")
        for poly, _n in faces:
            lines.append("f " + " ".join(str(offset + i) for i in range(len(poly))))
            offset += len(poly)
        items.append({"id": name, "k": kind, "colour": colour,
                      "dims_mm": {"w": round(x1 - x0, 1), "d": round(y1 - y0, 1), "h": round(z1 - z0, 1)},
                      "bbox": {"min": [round(v, 1) for v in (x0, y0, z0)],
                               "max": [round(v, 1) for v in (x1, y1, z1)]},
                      "centre": [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1), round((z0 + z1) / 2, 1)],
                      "faces": len(faces), "watertight": closed, "open_edges": open_edges,
                      "source_element": (element or {}).get("id"),
                      "prims": (element or {}).get("prims") or []})
    with open(obj_path, "w") as h:
        h.write(f"# {stem}: {len(solids)} solids from the reader's own model\n")
        h.write("\n".join(lines) + "\n")
    glb_path = os.path.join(out_dir, stem + ".glb")
    write_glb(stem, [(i["id"], solids[index][0]) for index, i in enumerate(items)], glb_path)
    lines_path = os.path.join(out_dir, stem + ".lines.json")
    texts_path = os.path.join(out_dir, stem + ".texts.json")
    lines_obj = os.path.join(out_dir, stem + ".lines.obj")
    with open(lines_path, "w") as h:
        json.dump(model.get("lines") or [], h, ensure_ascii=False)
    with open(texts_path, "w") as h:
        json.dump(model.get("texts") or [], h, ensure_ascii=False)
    with open(lines_obj, "w") as h:
        h.write(f"# {stem}: the drawing's lines, in the same coordinates as the solids\n")
        for line in model.get("lines") or []:
            pts = line.get("pts") or []
            if len(pts) < 2:
                continue
            h.write("o " + str(line.get("id")) + "\n")
            for x, y in pts:
                h.write(f"v {x:.3f} {y:.3f} 0.000\n")
            h.write("l " + " ".join(str(offset + i) for i in range(len(pts))) + "\n")
            offset += len(pts)
    missing = []
    kinds = {i["k"] for i in items}
    for part in ("floor", "stage", "seating"):
        if not any(part in k for k in kinds):
            missing.append({"what": part, "count": 0,
                            "why": "not in the model: no rule in the reader builds it"})
    manifest = {"file": os.path.basename(path), "path": path, "units": "mm", "wall_height": height,
                "counts": {k: counts.get(k) for k in ("walls", "openings", "columns", "plates", "stairs",
                                                      "rooms", "legend_items", "primitives", "modelled",
                                                      "unmodelled")},
                "solids": len(items),
                "lines": len(model.get("lines") or []),
                "texts": len(model.get("texts") or []),
                "dropped": counts.get("dropped"),
                "lines_file": lines_path, "texts_file": texts_path, "lines_obj": lines_obj,
                "glb": glb_path,
                "solids_watertight": sum(1 for i in items if i["watertight"]),
                "solids_open": sum(1 for i in items if not i["watertight"]),
                "items": items, "missing": missing}
    with open(manifest_path, "w") as h:
        json.dump(manifest, h, ensure_ascii=False, indent=1)
    print(json.dumps({"file": os.path.basename(path), "obj": obj_path, "manifest": manifest_path,
                      "solids": len(items), "watertight": manifest["solids_watertight"],
                      "open": manifest["solids_open"], "counts": manifest["counts"]}, ensure_ascii=False))


if __name__ == "__main__":
    for p in sys.argv[2:]:
        main(p, sys.argv[1])
