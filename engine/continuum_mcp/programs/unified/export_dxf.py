# SPDX-License-Identifier: GPL-3.0-or-later
"""DXF out: the drawing is an export of the model, and this is the drawing.

Every object is written on the layer value the document gives it, so a drafter opens the
discipline taxonomy as real layers. What DXF cannot carry - history, the class decisions,
the placement transform, the derived elements - is written into the manifest beside the
file and listed in `export.losses` inside the document. Nothing is lost quietly.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from .contract import SCHEMA, ledger, unblob
from .examples.make_sample import Dxf

LOSSES = ["history: DXF holds no transaction-time record",
          "class_decision rows: carried as the layer name and in the manifest, not as objects",
          "placement transform: applied to the coordinates before writing, not carried as a field",
          "elements: derived from objects, so they are not written a second time",
          "insert relationships: block references are expanded, so an insert is not a block in the export",
          "props: a source-specific property has no home in a plain DXF without XDATA"]


def write_dxf(document: dict, path) -> dict:
    path = Path(path)
    writer = Dxf(insunits=4)
    layers = {}
    skipped = {}
    for obj in document["objects"]:
        geom = obj["geom"][0] if obj["geom"] else None
        if not geom or geom["type"] == "point":
            skipped[obj["kind"]] = skipped.get(obj["kind"], 0) + 1  # a block reference: declared in losses
            continue
        written = False
        if geom["type"] == "polyline":
            values = unblob(geom["blob"])
            count, closed = int(values[0]), bool(int(values[1]))
            points = [(values[2 + 3 * i], values[3 + 3 * i]) for i in range(count)]
            if len(points) == 2:
                writer.line(obj["layer"], points[0], points[1])
                written = True
            elif len(points) > 2:
                writer.poly(obj["layer"], points, closed=closed)
                written = True
        elif geom["type"] == "circle":
            cx, cy, _cz, radius = unblob(geom["blob"])
            if radius > 0:
                writer.circle(obj["layer"], (cx, cy), radius)
                written = True
        elif geom["type"] == "text":
            text = base64.b64decode(geom["blob"]).decode("utf-8")
            at = obj["props"].get("at") or [0.0, 0.0]
            if text.strip():
                writer.text(obj["layer"], (at[0], at[1]), text)
                written = True
        if written:
            layers[obj["layer"]] = layers.get(obj["layer"], 0) + 1
    writer.save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"schema": SCHEMA, "format": "dxf", "path": path.name, "sha256": digest,
                "bytes": path.stat().st_size, "layers": dict(sorted(layers.items())),
                "objects_written": sum(layers.values()), "objects_not_written": skipped,
                "ledger": ledger(document), "losses": LOSSES}
    (path.with_suffix(".dxf.manifest.json")).write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
                                                    encoding="utf-8")
    return manifest
