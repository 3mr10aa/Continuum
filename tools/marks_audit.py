#!/usr/bin/env python3
"""The mark record has to be re-derivable, or it drifts.

Two things are checked here, and both had failed before this file existed:

* the counts block equals the arrays it summarises, and every row names a provider the
  catalogue carries. A record that describes more than the product is a lie that repeats on
  every page that quotes it.
* a mark has to be visible on the card it is drawn on. Ink below the readability floor is
  lifted toward white keeping its hue and its alpha, and the lift is written beside the mark
  in the record, so the file says what was done to the artwork instead of looking like the
  provider's original.

    python tools/marks_audit.py --check    # exit 1 on anything that drifted
    python tools/marks_audit.py --fix      # lift dark marks, rewrite the record
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "shell-slint" / "assets" / "providers"
SOURCES = ASSETS / "SOURCES.json"
CATALOGUE = ROOT / "shell-slint" / "assets" / "providers.merged.json"

# The surface a mark is drawn on. Every mark sits on its own fixed light plate - the same
# surface in both themes - so the ink is measured against the plate and not against the card.
# A logo drawn for a white page is invisible on a dark card, and lifting its colour would be
# recolouring somebody else's mark; a plate is what every application does instead.
CARD = (242, 243, 245)   # the plate a mark is drawn on, #f2f3f5
FLOOR = 3.0           # a graphic needs 3:1 against what it sits on to read at a glance
INK_ALPHA = 16        # below this the pixel is the anti-aliased edge, not the ink


def _lin(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb) -> float:
    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def ink_of(path: Path):
    with Image.open(path) as im:
        im = im.convert("RGBA")
        px = list(im.getdata())
    acc = [0.0, 0.0, 0.0]
    n = 0
    for r, g, b, a in px:
        if a < INK_ALPHA:
            continue
        n += 1
        acc[0] += r
        acc[1] += g
        acc[2] += b
    return None if n == 0 else tuple(round(v / n) for v in acc)


# The floor with a margin: a mark that lands exactly on 3.00 rounds to 2.999 on the next
# measurement and fails its own check.
TARGET = 3.2


def _scale(path: Path, k: float) -> None:
    with Image.open(path) as im:
        im = im.convert("RGBA")
        out = Image.new("RGBA", im.size)
        out.putdata([(min(255, round(r * k)), min(255, round(g * k)), min(255, round(b * k)), a)
                     for r, g, b, a in im.getdata()])
    out.save(path)


def whiten(path: Path) -> None:
    """A mark with no hue and dark ink gets the fill forced to white, alpha untouched.

    Scaling cannot lift black - nought times any factor is nought - and this is the case the
    record's own `rendered_by` describes: the fill forced to white so it reads on this page.
    Only marks with no hue take this path; a coloured mark keeps its hue and is scaled.
    """
    with Image.open(path) as im:
        im = im.convert("RGBA")
        out = Image.new("RGBA", im.size)
        out.putdata([(255, 255, 255, a) for _r, _g, _b, a in im.getdata()])
    out.save(path)


def lift(path: Path, ink):
    """Scale until the file itself clears the floor.

    Measured on the file after each pass, not computed from the mean before it: clipping at
    255 moves the mean, so a factor worked out on paper lands short.
    """
    if max(ink) - min(ink) < 24:          # no hue to keep: the ink is black or grey
        whiten(path)
        return ink_of(path), 0.0
    total = 1.0
    for _ in range(12):
        now = ink_of(path)
        if now is not None and contrast(now, CARD) >= TARGET:
            break
        _scale(path, 1.15)
        total *= 1.15
    return ink_of(path), round(total, 2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--fix", action="store_true")
    args = ap.parse_args()
    if not (args.check or args.fix):
        ap.error("one of --check or --fix is required")

    doc = json.loads(SOURCES.read_text(encoding="utf-8"))
    ids = {row["id"] for row in json.loads(CATALOGUE.read_text(encoding="utf-8"))["providers"]}
    problems = []

    for key, name in (("drawn", "marks"), ("no_mark", "no_mark"), ("letter_mark", "letter_mark_only")):
        if doc["counts"].get(key) != len(doc[name]):
            problems.append(f"counts.{key} says {doc['counts'].get(key)}, the array holds {len(doc[name])}")

    for name in ("marks", "no_mark", "letter_mark_only"):
        for row in doc[name]:
            pid = row if isinstance(row, str) else row.get("provider", "")
            if pid not in ids:
                problems.append(f"{name}: {pid} is not a provider the catalogue carries")

    lifted = []
    for pid, row in sorted(doc["marks"].items()):
        asset = ASSETS / f"{pid}.png"
        if not asset.exists():
            problems.append(f"{pid}: the record names a file and there is none")
            continue
        # The file is opaque now - the mark is drawn on its plate - so the ink is the colour
        # recorded when the plate was added. Measuring the flattened file would measure the
        # plate against itself.
        recorded = row.get("ink_rgb")
        ink = tuple(recorded) if recorded else ink_of(asset)
        if ink is None:
            problems.append(f"{pid}: no ink above {INK_ALPHA} alpha")
            continue
        # Each mark is drawn on its own plate, recorded beside it, and that plate is what its
        # ink is measured against: a dark mark on a light plate, a light mark on a dark one.
        plate = tuple(row.get("plate_rgb") or CARD)
        ratio = contrast(ink, plate)
        if ratio >= FLOOR:
            continue
        if args.fix:
            to, k = lift(asset, ink)
            row["lifted"] = {"why": f"ink {list(ink)} read {ratio:.2f}:1 on its plate {list(plate)}, below the {FLOOR}:1 floor",
                             "factor": k, "from": list(ink), "to": list(to),
                             "contrast_after": round(contrast(to, plate), 2)}
            lifted.append((pid, ink, to, k))
        else:
            problems.append(f"{pid}: ink {list(ink)} reads {ratio:.2f}:1 on its plate {list(plate)}, below the {FLOOR}:1 floor")

    if args.fix and lifted:
        doc["counts"] = {"drawn": len(doc["marks"]), "no_mark": len(doc["no_mark"]), "letter_mark": len(doc["letter_mark_only"])}
        SOURCES.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for pid, ink, to, k in lifted:
            print(f"lifted {pid}: {list(ink)} -> {list(to)} (x{k})")

    for p in problems:
        print("marks audit: " + p, file=sys.stderr)
    if problems:
        return 1
    total = len(doc["marks"]) + len(doc["no_mark"]) + len(doc["letter_mark_only"])
    print(f"marks audit: {len(doc['marks'])} drawn, {len(doc['no_mark'])} no mark, {len(doc['letter_mark_only'])} letter, {total} rows, {len(ids)} providers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
