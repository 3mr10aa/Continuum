# SPDX-License-Identifier: GPL-3.0-or-later
"""SVG out: the model as a vector sheet that opens anywhere, with no CAD program.

Why this exists: the drawing server's own export is an AutoCAD add-in, so on a machine
without AutoCAD `drawing.export` refuses with `EXPORT_NEEDS_AUTOCAD`. That refusal is
true and stays true. What was missing is a second way to get a 2D drawing out of a
model that is already here, and this is it: one `<g>` per layer, the same objects the
DXF export writes, and a manifest beside the file carrying the sha256, the layer counts
and the losses - the same contract `write_dxf` and `write_glb` keep.

The one thing a vector sheet has that a DXF does not is that a person can open it: in a
browser, in a printer dialog, in Inkscape. That is the whole point of the format here.

Y is flipped once, at the write: SVG counts downwards and a drawing counts upwards. The
flip is done on the coordinate rather than with a `scale(1,-1)` transform, because a
transform would also mirror every text run.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .contract import SCHEMA, ledger, unblob

LOSSES = ["history: an SVG holds no transaction-time record",
          "class_decision rows: carried as the group id and in the manifest, not as objects",
          "placement transform: applied to the coordinates before writing, not carried as a field",
          "elements: derived from objects, so they are not written a second time",
          "props: a source-specific property has no home in a plain SVG",
          "units: millimetres are written as user units, and the width/height say so"]

#: Layer colours, assigned by the layer's position in the sorted layer list, so the same
#: document always draws the same colours and two runs are byte-identical.
PALETTE = ("#1f6feb", "#d29922", "#3fb950", "#a371f7", "#f85149", "#39c5cf",
           "#db6d28", "#8b949e", "#e3b341", "#56d364", "#ff7b72", "#79c0ff")


def _decode(document):
    """(layer, kind, payload) for every object that can be drawn, in document order."""
    for obj in document["objects"]:
        geom = obj["geom"][0] if obj["geom"] else None
        if not geom or geom["type"] == "point":
            continue  # a block reference: named in `objects_not_written`, never dropped quietly
        if geom["type"] == "polyline":
            values = unblob(geom["blob"])
            count, closed = int(values[0]), bool(int(values[1]))
            points = [(values[2 + 3 * i], values[3 + 3 * i]) for i in range(count)]
            if len(points) > 1:
                yield obj["layer"], "polyline", (points, closed)
        elif geom["type"] == "circle":
            cx, cy, _cz, radius = unblob(geom["blob"])
            if radius > 0:
                yield obj["layer"], "circle", ((cx, cy), radius)
        elif geom["type"] == "text":
            text = base64.b64decode(geom["blob"]).decode("utf-8")
            at = obj["props"].get("at") or [0.0, 0.0]
            height = float(obj["props"].get("height") or 150.0)
            if text.strip():
                yield obj["layer"], "text", ((at[0], at[1]), text, height)


def _bounds(drawn):
    xs, ys = [], []
    for _layer, kind, payload in drawn:
        if kind == "polyline":
            xs.extend(p[0] for p in payload[0])
            ys.extend(p[1] for p in payload[0])
        elif kind == "circle":
            (cx, cy), radius = payload
            xs.extend((cx - radius, cx + radius))
            ys.extend((cy - radius, cy + radius))
        else:
            (x, y), text, height = payload
            xs.extend((x, x + height * max(1, len(text)) * 0.6))
            ys.extend((y, y + height))
    if not xs:
        return 0.0, 0.0, 1.0, 1.0
    return min(xs), min(ys), max(xs), max(ys)


def write_svg(document: dict, path) -> dict:
    path = Path(path)
    drawn = list(_decode(document))
    layers = sorted({layer for layer, _kind, _payload in drawn})
    colours = {layer: PALETTE[i % len(PALETTE)] for i, layer in enumerate(layers)}
    min_x, min_y, max_x, max_y = _bounds(drawn)
    width, height = max(max_x - min_x, 1.0), max(max_y - min_y, 1.0)
    margin = max(width, height) * 0.02
    stroke = max(1.0, max(width, height) / 1200.0)

    def y_of(value: float) -> float:
        return (max_y + margin) - value  # SVG counts down, a drawing counts up

    counts = {layer: 0 for layer in layers}
    skipped = {}
    body = []
    for obj in document["objects"]:
        if not obj["geom"] or obj["geom"][0]["type"] == "point":
            skipped[obj["kind"]] = skipped.get(obj["kind"], 0) + 1

    for layer in layers:
        colour = colours[layer]
        body.append(f'  <g id={quoteattr("layer-" + layer)} data-layer={quoteattr(layer)} '
                    f'stroke="{colour}" fill="none" stroke-width="{stroke:.3f}" '
                    f'stroke-linecap="round" stroke-linejoin="round">')
        for drawn_layer, kind, payload in drawn:
            if drawn_layer != layer:
                continue
            counts[layer] += 1
            if kind == "polyline":
                points, closed = payload
                tag = "polygon" if closed else "polyline"
                coords = " ".join(f"{x:.3f},{y_of(y):.3f}" for x, y in points)
                body.append(f'    <{tag} points="{coords}"/>')
            elif kind == "circle":
                (cx, cy), radius = payload
                body.append(f'    <circle cx="{cx:.3f}" cy="{y_of(cy):.3f}" r="{radius:.3f}"/>')
            else:
                (x, y), text, text_height = payload
                # Arabic and Hebrew runs are marked as such: a browser lays them out
                # correctly without the hint, but a simpler renderer (a PDF printer, an
                # image converter) reverses them without it.
                rtl = any("\u0590" <= ch <= "\u08ff" or "\ufb1d" <= ch <= "\ufdff" for ch in text)
                direction = ' direction="rtl" unicode-bidi="embed"' if rtl else ""
                body.append(f'    <text x="{x:.3f}" y="{y_of(y):.3f}" font-size="{text_height:.3f}" '
                            f'fill="{colour}" stroke="none"{direction} '
                            f'font-family="Segoe UI, DejaVu Sans, sans-serif">{escape(text)}</text>')
        body.append("  </g>")

    title = document.get("project")
    if isinstance(title, dict):
        title = title.get("name") or title.get("id")
    title = str(title or "Continuum model")

    header = (f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
              f'width="{width + 2 * margin:.3f}mm" height="{height + 2 * margin:.3f}mm" '
              f'viewBox="{min_x - margin:.3f} 0 {width + 2 * margin:.3f} {height + 2 * margin:.3f}">\n'
              f'  <title>{escape(title)}</title>')
    path.write_text("\n".join([header, *body, "</svg>", ""]), encoding="utf-8")

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"schema": SCHEMA, "format": "svg", "path": path.name, "sha256": digest,
                "bytes": path.stat().st_size, "layers": dict(sorted(counts.items())),
                "objects_written": sum(counts.values()), "objects_not_written": skipped,
                "extents": {"min_x": min_x, "min_y": min_y, "max_x": max_x, "max_y": max_y},
                "ledger": ledger(document), "losses": LOSSES}
    (path.with_suffix(".svg.manifest.json")).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest
