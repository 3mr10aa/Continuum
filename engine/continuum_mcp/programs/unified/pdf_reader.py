# SPDX-License-Identifier: GPL-3.0-or-later
"""EXPERIMENTAL: vector PDF drawings -> the same entity shape as the DXF reader.

Needs the optional package `pdfplumber` (MIT). A PDF has no layers and no real
units, so one PDF page is mapped to one category given by the caller, and the
drawing scale (1:100 -> 100) must be supplied. Scanned (raster) pages yield nothing.

A PDF has no entity types either, but a page carries countable objects: vector lines,
rectangles, curves and words. Those are counted per type for the ledger, and raster
images are counted and named as unread - a scan is not a drawing, and this reader will
not invent lines for one. `all_pages=True` reads every page, so a 22-sheet set is not
silently one sheet.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

#: Arabic, Hebrew and their presentation forms: a PDF writes these in visual order.
RTL = re.compile(r"[\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\uFB1D-\uFDFF\uFE70-\uFEFF]")
#: A run of Latin letters, digits and their punctuation, which keeps its own order.
LTR_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.,:;/%+\-]*")


def to_logical(text: str) -> str:
    """A PDF's visual order -> the logical order a person reads.

    Reverse the string, then put every Latin or numeric run back the right way round. Pure
    Arabic comes out correct because reversing it is exactly the reordering it needs; a mixed
    string keeps its numbers and Latin words in order. Punctuation that mirrors - brackets,
    angle quotes - is not mirrored yet, and a right-to-left string inside a left-to-right
    paragraph needs the full Unicode bidi algorithm, which this is not.
    """
    if not RTL.search(text):
        return text
    return LTR_RUN.sub(lambda match: match.group(0)[::-1], text[::-1])

POINT_MM = 25.4 / 72.0
COUNTS = ("LINE", "RECT", "CURVE", "TEXT", "IMAGE")


def _read_sheet(sheet, k: float, layer: str, entities: list, totals: dict) -> None:
    """One page's objects into the shared entity list and the running per-type totals."""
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
    for rect in sheet.rects:
        add("poly", [point(rect["x0"], rect["top"]), point(rect["x1"], rect["top"]),
                     point(rect["x1"], rect["bottom"]), point(rect["x0"], rect["bottom"])], closed=True)
    for curve in sheet.curves:
        pts = [point(x, top) for x, top in curve["pts"]]
        if len(pts) > 1:
            add("poly", pts)
    words = sheet.extract_words(keep_blank_chars=True)
    for word in words:
        add("text", [point(word["x0"], word["bottom"])], text=to_logical(word["text"]))
    totals["LINE"] += len(sheet.lines)
    totals["RECT"] += len(sheet.rects)
    totals["CURVE"] += len(sheet.curves)
    totals["TEXT"] += len(words)
    totals["IMAGE"] += len(sheet.images)


def read_pdf(path, scale: float, layer: str, page: int = 0, all_pages: bool = False) -> dict:
    try:
        import pdfplumber
    except ImportError as exc:
        raise ValueError("PDF input needs the optional package pdfplumber") from exc
    if not scale or scale <= 0:
        raise ValueError("PDF input needs a positive drawing 'scale' (100 for 1:100)")
    path = Path(path)
    k = POINT_MM * scale
    entities, totals = [], {name: 0 for name in COUNTS}
    with pdfplumber.open(path) as pdf:
        pages_total = len(pdf.pages)
        wanted = list(range(pages_total)) if all_pages else [page]
        for index in wanted:
            _read_sheet(pdf.pages[index], k, layer, entities, totals)
    if not entities:
        raise ValueError(f"{path.name}: no vector content (a scanned page is not supported)")
    unsupported = {"IMAGE": totals["IMAGE"]} if totals["IMAGE"] else {}
    arabic = any("\u0600" <= ch <= "\u06ff" for e in entities for ch in (e.get("text") or ""))
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "insunits": 0,
            "units_assumed": True, "scale_mm": k, "entities": entities, "unsupported": unsupported,
            "pages_total": pages_total, "pages_read": [p + 1 for p in wanted],
            "records": {name: value for name, value in totals.items() if value},
            "records_source": "the page's own objects: a PDF has no entity types, so this is what the "
                              "page carries (vector lines, rectangles, curves, words) and the raster "
                              "images it carries unread",
            # An Arabic PDF's text layer is in visual order, so the words come back reversed.
            # Reordering is a separate piece of work; until it exists the reader says so rather
            # than passing reversed Arabic off as text a person can read.
            "notes": ["text was reordered from the PDF's visual order to logical order; mirrored "
                      "brackets and a right-to-left run inside a left-to-right paragraph are not "
                      "handled"] if arabic else []}
