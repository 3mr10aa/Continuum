"""Two frames of the same drawing, and what changed between them.

This is the check that caught what 1,199 tests and a green counter did not: run 52938795343
photographed Overall_Plan.dwg and the dimension cell read "3.00 × 0.23 × 40.31 م" where the frame
before it read "40.31 × 0.23 × 3.00 م". Every gate was green - the counter counts marks, not the
order the marks make - and the only thing that said so was two pictures side by side.

What it prints, and why each part is there:

  the region      the box, in pixels, where the two frames differ. A frame pair that differs
                  everywhere says the drawing changed; one that differs in a box says a line did.
  the pixels      how many pixels differ, and of how many. A number, so two runs can be compared
                  without a person squinting at a picture.
  the crop        one image with the before above the after, magnified, saved beside the frames.
                  The eye is the instrument here, and a crop is what it can read.
  the text        the lines the app said it drew, from the logs the two runs wrote, side by side.
                  A picture says a line changed; only the text says what it says now. Without it a
                  reviewer is comparing two pictures and guessing which is right.

A difference in a text region without the text beside it is a picture, not a finding. That is why
--before-log and --after-log are read when they are given, and why the report says which of them
was missing rather than leaving the gap silent.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from PIL import Image, ImageChops

#: A pixel counts as changed when its colour moved by more than this, summed over the three
#: channels. JPEG-free PNGs of the same build differ by nothing at all; a redrawn glyph differs by
#: hundreds. Eight is above the noise of a compositor's rounding and below one grey glyph.
THRESHOLD = 8

#: The lines the app prints about the two text lines on the page, taken from its own log.
TEXT_LINES = ("page_moment: strip", "page_moment: reason", "page: applied", "gate counters:")


def text_of(log_path):
    """The app's own account of what it drew, from the log of the run that drew it."""
    if not log_path or not os.path.exists(log_path):
        return None
    found = []
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if any(marker in line for marker in TEXT_LINES):
                found.append(line.rstrip("\n"))
    return found


def compare(before_path, after_path, out_dir, name):
    before = Image.open(before_path).convert("RGB")
    after = Image.open(after_path).convert("RGB")
    if before.size != after.size:
        raise SystemExit(f"the two frames are different sizes ({before.size} and {after.size}), so "
                         f"nothing on them can be compared pixel by pixel")
    diff = ImageChops.difference(before, after)
    box = diff.getbbox()
    total = before.size[0] * before.size[1]
    if box is None:
        return {"region": None, "changed": 0, "total": total, "crop": None}
    # Counted on the same threshold the box uses, so the number and the box cannot disagree.
    mask = diff.convert("L").point(lambda v: 255 if v > THRESHOLD else 0)
    changed = mask.histogram()[255]
    crop_path = os.path.join(out_dir, f"{name}-crop.png")
    pad = 12
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(before.size[0], x1 + pad), min(before.size[1], y1 + pad)
    left, top = before.crop((x0, y0, x1, y1)), after.crop((x0, y0, x1, y1))
    w, h = left.size
    scale = max(1, min(4, 1400 // max(1, w)))
    stacked = Image.new("RGB", (w, h * 2 + 6), (255, 0, 0))
    stacked.paste(left, (0, 0))
    stacked.paste(top, (0, h + 6))
    stacked = stacked.resize((w * scale, (h * 2 + 6) * scale), Image.LANCZOS)
    stacked.save(crop_path)
    return {"region": (x0, y0, x1, y1), "changed": changed, "total": total, "crop": crop_path}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="", help="a directory holding baseline.json and its frame")
    parser.add_argument("--before", default="")
    parser.add_argument("--after", required=True)
    parser.add_argument("--out", default="out")
    parser.add_argument("--name", default="frame-diff")
    parser.add_argument("--before-log", default="", help="the app.log of the run that took --before")
    parser.add_argument("--after-log", default="", help="the app.log of the run that took --after")
    args = parser.parse_args()

    if args.baseline:
        # The baseline is a file in the repository, and its own record says which run, commit and
        # date it came from. Printed beside the commit being compared, because a baseline from an
        # old commit is a difference with a cause, and one that hides its age is a difference
        # nobody can explain.
        record = os.path.join(args.baseline, "baseline.json")
        if not os.path.exists(record):
            raise SystemExit(f"no baseline.json in {args.baseline}")
        with open(record, encoding="utf-8") as handle:
            meta = json.load(handle)
        if not meta.get("commit"):
            raise SystemExit(f"{record} names no commit: a baseline that does not say what drew it "
                             f"cannot be compared against anything")
        args.before = args.before or os.path.join(args.baseline, meta.get("frame") or "gate-user-drawing.png")
        print(f"frame diff: baseline run {meta.get('run')} commit {meta.get('commit')} taken {meta.get('date')}")

    if not args.before:
        raise SystemExit("give --before, or --baseline with a baseline.json that names its frame")

    os.makedirs(args.out, exist_ok=True)
    result = compare(args.before, args.after, args.out, args.name)
    if result["region"] is None:
        print(f"frame diff: {args.before} and {args.after} are the same pixels "
              f"({result['total']} of {result['total']} unchanged)")
        return 0
    x0, y0, x1, y1 = result["region"]
    print(f"frame diff: region x{x0}-{x1} y{y0}-{y1}, {result['changed']} of {result['total']} "
          f"pixels changed (threshold {THRESHOLD})")
    print(f"frame diff: the before above the after, magnified: {result['crop']}")

    before_text = text_of(args.before_log)
    after_text = text_of(args.after_log)
    if before_text is None or after_text is None:
        missing = [label for label, value in (("--before-log", before_text), ("--after-log", after_text))
                   if value is None]
        print(f"frame diff: no text to compare - {', '.join(missing)} was not given or does not exist. "
              f"A difference in a text region without the two texts is a picture, not a finding.")
        return 0
    print("frame diff: the lines the app said it drew, before then after")
    for line in before_text:
        print(f"  before | {line}")
    for line in after_text:
        print(f"  after  | {line}")
    same = before_text == after_text
    print(f"frame diff: the app's own text lines are {'identical' if same else 'different'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
