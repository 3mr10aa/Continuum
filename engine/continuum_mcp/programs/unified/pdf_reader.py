# SPDX-License-Identifier: GPL-3.0-or-later
"""EXPERIMENTAL: vector PDF drawings -> the same entity shape as the DXF reader.

Needs the optional package `pdfplumber` (MIT). A PDF has no layers and no real
units, so one PDF page is mapped to one category given by the caller, and the
drawing scale (1:100 -> 100) must be supplied. Scanned (raster) pages yield nothing.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

POINT_MM = 25.4 / 72.0


def read_pdf(path, scale: float, layer: str, page: int = 0) -> dict:
    try:
        import pdfplumber
    except ImportError as exc:
        raise ValueError("PDF input needs the optional package pdfplumber") from exc
    if not scale or scale <= 0:
        raise ValueError("PDF input needs a positive drawing 'scale' (100 for 1:100)")
    path = Path(path)
    k = POINT_MM * scale
    entities = []
    with pdfplumber.open(path) as pdf:
        pages_total = len(pdf.pages)
        sheet = pdf.pages[page]
        height = sheet.height

        def point(x, top):
            return (x * k, (height - top) * k)

        def add(kind, pts, closed=False, **extra):
            entities.append({"type": kind, "layer": layer, "handle": f"p{len(entities)}", "pts": pts,
                             "closed": closed, **extra})

        for line in sheet.lines:
            add("line", [point(line["x0"], line["top"]), point(line["x1"], line["bottom"])]
                if (line["x1"] - line["x0"]) * (line.get("y0", 0) - line.get("y1", 0)) <= 0 else
                [point(line["x0"], line["bottom"]), point(line["x1"], line["top"])])
        for r in sheet.rects:
            add("poly", [point(r["x0"], r["top"]), point(r["x1"], r["top"]),
                         point(r["x1"], r["bottom"]), point(r["x0"], r["bottom"])], closed=True)
        for curve in sheet.curves:
            pts = [point(x, top) for x, top in curve["pts"]]
            if len(pts) > 1:
                add("poly", pts)
        for word in sheet.extract_words(keep_blank_chars=True):
            add("text", [point(word["x0"], word["bottom"])], text=word["text"])
    if not entities:
        raise ValueError(f"{path.name}: no vector content (a scanned page is not supported)")
    # A PDF has no entity types, but the page does carry countable objects: vector lines,
    # rectangles, curves and words. Raster images are counted and named as unread, because a
    # scan is not a drawing and this reader will not invent lines for one.
    records = {"LINE": len(sheet.lines), "RECT": len(sheet.rects), "CURVE": len(sheet.curves),
               "TEXT": len(sheet.extract_words(keep_blank_chars=True)), "IMAGE": len(sheet.images)}
    unsupported = {"IMAGE": records["IMAGE"]} if records["IMAGE"] else {}
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "insunits": 0,
            "units_assumed": True, "scale_mm": k, "entities": entities, "unsupported": unsupported,
            "pages_total": pages_total, "pages_read": [page + 1],
            # An Arabic PDF's text layer is in visual order, so the words come back reversed.
            # Reordering is a separate piece of work; until it exists the reader says so rather
            # than passing reversed Arabic off as text a person can read.
            "notes": ["text is extracted in the PDF's visual order; Arabic reads reversed until a "
                      "bidi pass exists"] if any("\u0600" <= ch <= "\u06ff" for e in entities
                                                 for ch in (e.get("text") or "")) else [],
            "records": {k: v for k, v in records.items() if v},
            "records_source": "the page's own objects: a PDF has no entity types, so this is what the "
                              "page carries (vector lines, rectangles, curves, words) and the raster "
                              "images it carries unread"}
