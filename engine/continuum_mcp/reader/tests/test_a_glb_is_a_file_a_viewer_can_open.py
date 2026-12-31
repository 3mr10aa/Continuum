# SPDX-License-Identifier: GPL-3.0-or-later
"""A GLB is a file a viewer can open, or it is not an output.

The exporter wrote a GLB and returned a manifest with a sha256, a mesh count and the format's
name - a success - while every primitive after the first pointed at accessor `len(meshes) * 2`
of the two accessors that existed. The file loaded and showed the first mesh; the rest of the
building was referenced by numbers that do not exist. The root node also carried no Z-up to
Y-up rotation, so a building that did load lay on its side.

This test reads the bytes back with its own parser - not the exporter's - and checks what a
viewer checks: the header, the accessor references, the index bounds, and the rotation that
turns the model's +Z into the viewer's +Y.
"""
from __future__ import annotations

import json
import math
import struct

import pytest

from continuum_mcp.programs.unified.export_glb import GlbError, check_glb, write_glb


def _element(name, x, category="wall"):
    return {"id": name, "category": category, "layer": "A-WALL",
            "footprint": [(x, 0.0), (x + 200.0, 0.0), (x + 200.0, 4000.0), (x, 4000.0)],
            "z0": 0.0, "z1": 3000.0, "inferred": []}


def _document():
    return {"schema": "canonical-bim/1",
            "project": {"name": "two walls"},
            "sources": [], "coverage": [], "objects": [],
            "elements": [_element("W1", 0.0), _element("W2", 5000.0)]}


def _read_glb(path):
    raw = path.read_bytes()
    magic, version, total = struct.unpack("<4sII", raw[:12])
    assert magic == b"glTF" and version == 2
    assert total == len(raw), (total, len(raw))
    at = 12
    chunks = {}
    while at < len(raw):
        length, kind = struct.unpack("<I4s", raw[at:at + 8])
        chunks[kind] = raw[at + 8:at + 8 + length]
        at += 8 + length
    document = json.loads(chunks[b"JSON"].decode("utf-8"))
    return document, chunks[b"BIN\0"]


def _indices(document, binary, accessor_number):
    accessor = document["accessors"][accessor_number]
    view = document["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    count = accessor["count"]
    return list(struct.unpack(f"<{count}I", binary[start:start + count * 4]))


@pytest.fixture
def written(tmp_path):
    path = tmp_path / "model.glb"
    manifest = write_glb(_document(), path)
    return path, manifest


def test_every_primitive_points_at_an_accessor_that_exists(written):
    path, manifest = written
    document, _binary = _read_glb(path)
    assert manifest["meshes"] == 2
    assert len(document["meshes"]) == 2
    for mesh in document["meshes"]:
        for prim in mesh["primitives"]:
            for slot, ref in list(prim["attributes"].items()) + [("indices", prim["indices"])]:
                assert 0 <= ref < len(document["accessors"]), (mesh["name"], slot, ref)


def test_every_index_is_inside_the_positions_it_indexes(written):
    path, _manifest = written
    document, binary = _read_glb(path)
    positions = document["accessors"][0]
    assert positions["type"] == "VEC3"
    for mesh in document["meshes"]:
        values = _indices(document, binary, mesh["primitives"][0]["indices"])
        assert values, mesh["name"]
        assert max(values) < positions["count"], (mesh["name"], max(values), positions["count"])


def test_the_model_is_turned_from_z_up_to_y_up(written):
    path, _manifest = written
    document, _binary = _read_glb(path)
    root = document["nodes"][document["scenes"][document["scene"]]["nodes"][0]]
    quaternion = root.get("rotation")
    assert quaternion is not None, "a Z-up model with no rotation loads on its side"
    x, y, z, w = quaternion
    assert math.isclose(x * x + y * y + z * z + w * w, 1.0, rel_tol=1e-9)
    # Rotate the model's up vector (0, 0, 1) by the quaternion: it must come out as (0, 1, 0).
    ux, uy, uz = 0.0, 0.0, 1.0
    rx = w * ux + y * uz - z * uy
    ry = w * uy + z * ux - x * uz
    rz = w * uz + x * uy - y * ux
    rw = -x * ux - y * uy - z * uz
    out = (rx * w + rw * -x + ry * -z - rz * -y,
           ry * w + rw * -y + rz * -x - rx * -z,
           rz * w + rw * -z + rx * -y - ry * -x)
    assert [round(v, 6) for v in out] == [0.0, 1.0, 0.0], out


def test_a_glb_with_a_dangling_accessor_is_refused_not_reported_written(tmp_path):
    """The check itself, on a document a broken exporter would have produced."""
    document = {
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"}],
        "bufferViews": [{"buffer": 0, "byteLength": 48}],
        "meshes": [{"name": "W1", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
    }
    with pytest.raises(GlbError) as caught:
        check_glb(document, [0, 1, 2])
    assert "accessor 1" in str(caught.value)
